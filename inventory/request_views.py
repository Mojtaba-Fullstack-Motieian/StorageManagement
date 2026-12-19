import csv
import json
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django.views.decorators.cache import never_cache
from django.conf import settings
from django.forms import formset_factory
from base64 import b64encode

from accounts.models import Role, User
from .forms import ItemForm, JalaliDateField
from .models import ApprovalPolicy, AuditEvent, Category, DocumentLine, DocumentStatus, DocumentType, GoodsRequest, Item, ItemUnit, ItemUnitStatus, Notification, Project, RequestCase, RequestChatMessage, RequestStatus as State, Task, Unit, unit_allows_decimal
from .services import PostingError, active_reservations_for, available_stock_for, reserved_quantities_map, reserved_quantity_for
from .workflow import active_users, audit, can_finance_chat, can_propose_supply, event, process, receive_purchase_to_warehouse


OPERATIONAL = (Role.EMPLOYEE, Role.MIDDLE, Role.CEO, Role.STOREKEEPER, Role.FINANCE)
SPEC_HISTORY_KINDS = ("matched", "new_item_purchase", "spec_sent", "spec_confirmed", "spec_rejected",
                      "split_proposed", "split_confirmed", "split_rejected")
WAREHOUSE_RESPONSE_KINDS = ("matched", "new_item_purchase", "spec_sent", "split_proposed", "converted_to_purchase",
                            "split_purchase_created", "sent_for_approval", "referred")


class RequestForm(forms.ModelForm):
    requested_quantity = forms.DecimalField(label="مقدار درخواستی", min_value=Decimal(".001"), max_digits=14, decimal_places=3)
    requested_unit = forms.ChoiceField(label="واحد شمارش")
    needed_to = JalaliDateField(label="نیاز تا تاریخ")

    class Meta:
        model = GoodsRequest
        fields = ("description", "requested_quantity", "purpose", "requested_unit", "needed_to", "explanation")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["purpose"].required = True
        self.fields["requested_unit"].choices = [("", "— انتخاب واحد —")] + [
            (unit.name, unit.name) for unit in Unit.objects.filter(is_active=True)
        ]

    def clean(self):
        data = super().clean()
        quantity, unit_name = data.get("requested_quantity"), data.get("requested_unit")
        if (
            quantity is not None
            and unit_name
            and not unit_allows_decimal(name=unit_name)
            and quantity != quantity.to_integral_value()
        ):
            self.add_error("requested_quantity", f"برای واحد «{unit_name}» مقدار باید عدد صحیح باشد.")
        return data


class CaseForm(forms.ModelForm):
    class Meta:
        model = RequestCase
        fields = ("project", "task", "explanation")
        labels = {"project": "پروژه", "task": "تسک"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["project"].required = True
        self.fields["task"].required = True
        self.fields["project"].queryset = Project.objects.filter(is_active=True)
        self.fields["project"].empty_label = "— انتخاب پروژه —"
        tasks = Task.objects.filter(is_active=True, project__is_active=True).select_related("project")
        if self.instance.project_id:
            tasks = tasks.filter(project_id=self.instance.project_id)
        self.fields["task"].queryset = tasks
        self.fields["task"].empty_label = "— انتخاب تسک —"

    def clean(self):
        data = super().clean()
        project, task = data.get("project"), data.get("task")
        if task and project and task.project_id != project.pk:
            self.add_error("task", "تسک انتخاب‌شده متعلق به این پروژه نیست.")
        return data


class ReviewForm(forms.Form):
    item = forms.ModelChoiceField(label="کالای پیشنهادی", queryset=Item.objects.none())
    quantity = forms.DecimalField(label="مقدار پیشنهادی", min_value=Decimal(".001"), max_digits=14, decimal_places=3, required=False)
    preview_stock = forms.DecimalField(required=False, min_value=0, max_digits=14, decimal_places=3, widget=forms.HiddenInput)
    middle = forms.ModelChoiceField(label="مدیر میانی", queryset=User.objects.none(), required=False)
    reason = forms.CharField(label="توضیح پیشنهاد (اختیاری)", max_length=500, required=False)

    def __init__(self, *args, req, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["item"].queryset = Item.objects.filter(is_active=True)
        self.fields["middle"].queryset = active_users(Role.MIDDLE).exclude(pk=req.requester_id)
        self.fields["item"].initial = req.item_id
        self.fields["quantity"].initial = (req.available_quantity + req.shortfall_quantity
                                           if req.status in (State.SPLIT_REJECTED, State.SPLIT_REVIEW, State.SPLIT_CONFIRMED)
                                           else req.quantity)
        if req.requester.supervisor_id:
            self.fields.pop("middle", None)
        else:
            self.fields["middle"].initial = req.middle_id

    def clean(self):
        data = super().clean()
        if len(self.data.getlist("decision")) > 1:
            raise ValidationError("صفحه را بازخوانی و فقط یک پیشنهاد ثبت کنید.")
        return data


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def create(request):
    if request.user.role not in OPERATIONAL:
        raise PermissionDenied
    data = request.POST if request.method == "POST" else None
    form = CaseForm(data)
    forms = formset_factory(RequestForm, can_delete=True, extra=0, min_num=1, max_num=100, validate_min=True, validate_max=True)(data, prefix="lines")
    if form.is_valid() and forms.is_valid():
        actor = User.objects.select_for_update().get(pk=request.user.pk, is_active=True)
        if hasattr(actor, "clearance"):
            form.add_error(None, "در زمان تسویه، ثبت درخواست جدید مجاز نیست.")
        elif not actor.signature_png:
            form.add_error(None, "ابتدا تصویر امضای خود را ثبت کنید")
        else:
            case = form.save(commit=False)
            case.requester = actor
            case.save()
            for position, line in enumerate((line for line in forms if line.has_changed() and not line.cleaned_data.get("DELETE")), 1):
                req = line.save(commit=False)
                req.case = case
                req.position = position
                req.requester = actor
                req.quantity = req.requested_quantity
                req.save()
                event(req, actor, "requested", after=req.status, signed=position == 1)
            return redirect("inventory:request_detail", pk=case.pk)
    return render(request, "inventory/request_create.html", {
        "form": form, "lines": forms,
        "task_projects": {str(task.pk): task.project_id for task in form.fields["task"].queryset},
    })


def approvals(user):
    from .custody import pending_for
    if user.role == Role.MIDDLE:
        return Q(middle=user, status__in=(State.PURCHASE_MIDDLE, State.MIDDLE)) | pending_for(user)
    if user.role == Role.CEO:
        return ~Q(requester=user) & (
            (Q(status=State.CEO) & (Q(middle__isnull=True) | Q(middle__is_active=True)))
            | Q(proposed_item_confirmed=True, proposed_item__isnull=False)
            | pending_for(user)
        )
    if user.role == Role.FINANCE:
        return Q(status__in=(State.FINANCE_CHAT, State.FINANCE_WAIT), purchase=True) & ~Q(requester=user)
    raise PermissionDenied


def route_issues():
    return (
        Q(status=State.ROUTE)
        | Q(status__in=(State.MIDDLE, State.PURCHASE_MIDDLE, State.CEO), middle__is_active=False)
        | Q(status=State.CEO, ceo__is_active=False)
    )


INBOX_STAGE_FILTERS = (
    ("all", "همه"),
    ("new", "جدید"),
    ("spec", "تبادل مشخصات و تفکیک"),
    ("finance", "خرید و مالی"),
    ("route", "نیازمند تعیین مسیر"),
    ("responded", "پاسخ‌داده‌شده"),
)


def _inbox_stage_query(stage):
    responded = Q(Exists(AuditEvent.objects.filter(
        goods_request_id=OuterRef("pk"), kind__in=WAREHOUSE_RESPONSE_KINDS,
    )))
    all_q = (
        Q(status__in=(
            State.NEW, State.SPEC_DRAFT, State.SPEC_REJECTED, State.SPEC_CONFIRMED,
            State.SPLIT_REJECTED, State.SPLIT_CONFIRMED,
            State.FINANCE_PRICING, State.FINANCE_CHAT, State.FINANCE_WAIT,
            State.FINANCE_FUNDED, State.PURCHASED, State.ARRIVED_WAREHOUSE,
        ))
        | route_issues() | responded
    )
    if stage == "new":
        return Q(status=State.NEW)
    if stage == "spec":
        return Q(status__in=(
            State.SPEC_DRAFT, State.SPEC_REJECTED, State.SPEC_CONFIRMED,
            State.SPLIT_REJECTED, State.SPLIT_CONFIRMED,
        ))
    if stage == "finance":
        return Q(status__in=(
            State.FINANCE_PRICING, State.FINANCE_CHAT, State.FINANCE_WAIT,
            State.FINANCE_FUNDED, State.PURCHASED, State.ARRIVED_WAREHOUSE,
        ))
    if stage == "route":
        return route_issues()
    if stage == "responded":
        return responded
    return all_q


@login_required
def queue(request, mode):
    user = request.user
    stage = (request.GET.get("stage") or "all").strip()
    stage_tabs = []
    if mode == "mine" and user.role in OPERATIONAL:
        query, title = Q(requester=user), "درخواست‌های من"
    elif mode == "approvals":
        query, title = approvals(user), "تأییدهای منتظر من"
    elif mode in ("new", "ready") and user.can_post_inout:
        if mode == "new":
            valid_stages = {code for code, _ in INBOX_STAGE_FILTERS}
            if stage not in valid_stages:
                stage = "all"
            query = _inbox_stage_query(stage)
            title = "کارتابل انبار"
            for code, label in INBOX_STAGE_FILTERS:
                counts = GoodsRequest.objects.filter(_inbox_stage_query(code)).aggregate(
                    cases=Count("case_id", distinct=True),
                    standalone=Count("pk", filter=Q(case_id__isnull=True)),
                )
                stage_tabs.append({
                    "code": code,
                    "label": label,
                    "count": counts["cases"] + counts["standalone"],
                    "active": code == stage,
                })
        else:
            query, title = Q(status=State.READY), "آماده تحویل"
    else:
        raise PermissionDenied
    matching = GoodsRequest.objects.filter(query).order_by("-pk")
    rows = []
    seen = set()
    for row in matching:
        key = (bool(row.case_id), row.case_id or row.pk)
        if key in seen:
            continue
        seen.add(key)
        rows.append(row)
    return render(
        request,
        "inventory/workflow_list.html",
        {"title": title, "rows": rows, "mode": mode, "stage": stage, "stage_tabs": stage_tabs},
    )


class NewPurchaseItemForm(ItemForm):
    purchase_quantity = forms.DecimalField(
        label="تعداد خرید", min_value=Decimal(".001"), max_digits=14, decimal_places=3,
        widget=forms.NumberInput(attrs={"class": "form-input", "step": "any"}),
    )
    final_price = forms.DecimalField(
        label="قیمت نهایی (تومان)", min_value=1, max_digits=16, decimal_places=0,
        help_text="قیمت کل خرید را وارد کنید. مبلغ قطعی حسابداری بعداً از روی فاکتور ثبت می‌شود.",
        widget=forms.NumberInput(attrs={"class": "form-input"}),
    )
    vendor_name = forms.CharField(
        label="نام فروشنده", max_length=200, widget=forms.TextInput(attrs={"class": "form-input"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.pop("is_active")

    def item_data(self):
        item = self.save(commit=False)
        attributes = [Item._meta.get_field(name).attname for name in ItemForm.Meta.fields if name != "is_active"]
        return {name: getattr(item, name) for name in attributes}


def _pricing_fields(req, include_middle=False):
    fields = {
        "estimated_price_toman": forms.DecimalField(
            label="قیمت برآوردی (تومان)", min_value=1, max_digits=16, decimal_places=0,
            initial=req.estimated_price_toman,
            widget=forms.NumberInput(attrs={"class": "form-input", "dir": "ltr"}),
        ),
        "vendor_name": forms.CharField(
            label="نام فروشنده", max_length=200,
            initial=req.vendor_name,
            widget=forms.TextInput(attrs={"class": "form-input", "placeholder": "نام فروشگاه یا تأمین‌کننده"}),
        ),
    }
    if include_middle and req.requester.supervisor_id:
        fields["middle"] = forms.ModelChoiceField(
            label="مدیر میانی", required=False,
            queryset=active_users(Role.MIDDLE).exclude(pk=req.requester_id),
            initial=req.middle_id or req.requester.supervisor_id,
        )
    return fields


def fields_for(req, user):
    actions = {}
    required_reason = lambda: forms.CharField(label="دلیل", max_length=500)
    status = req.status
    if user.can_post_inout:
        if user.pk != req.requester_id and can_propose_supply(req):
            actions["review"] = ("ویرایش پیشنهاد و تغییر کالا" if req.purchase or req.spec_round else "پیشنهاد تأمین کالا", {})
        if status == State.SPEC_DRAFT or (status == State.SPEC_REJECTED and req.purchase and not req.pending_item_data and not req.item_id):
            actions["send_spec"] = (
                "ارسال مشخصات به متقاضی",
                {"spec_text": forms.CharField(
                    label="مشخصات کالا برای متقاضی",
                    widget=forms.Textarea(attrs={"rows": 4}),
                    help_text="مشخصات دقیق کالای مورد نظر را بدون محدودیت طول بنویسید.",
                )},
            )
        if status == State.SPLIT_CONFIRMED or (status == State.SPEC_CONFIRMED and not req.purchase):
            send_fields = {}
            if req.requester.supervisor_id or req.middle_id:
                send_fields["middle"] = forms.ModelChoiceField(
                    label="مدیر میانی", required=False,
                    queryset=active_users(Role.MIDDLE).exclude(pk=req.requester_id),
                    initial=req.middle_id or req.requester.supervisor_id,
                )
            actions["send_approvals"] = ("ارسال برای دریافت مجوز", send_fields)
        if status == State.SPEC_CONFIRMED and req.purchase:
            if req.pending_item_data:
                actions["send_approvals"] = ("ارسال خرید برای تأیید", {})
            else:
                actions["submit_finance_price"] = (
                    "ثبت برآورد قیمت، فروشنده و ارسال برای تأیید",
                    _pricing_fields(req, include_middle=True),
                )
        if status == State.READY and req.item_id and (not req.purchase or req.purchase_receipt_document_id):
            units = {"units": forms.ModelMultipleChoiceField(
                label="انتخاب قطعات و شماره سریال برای تحویل",
                queryset=ItemUnit.objects.filter(item=req.item, status=ItemUnitStatus.IN_STOCK),
                widget=forms.CheckboxSelectMultiple,
                help_text="به تعداد تأییدشده، قطعات قابل تحویل را انتخاب کنید؛ شماره سریال پس از ثبت تحویل در فرم چاپی درج می‌شود.",
            )} if req.item.is_serial_tracked else {}
            actions["deliver"] = ("ثبت قطعی تحویل", units)
            if not req.purchase:
                actions["refresh"] = ("بازبینی سیاست کالا", {})
        middle_ok = bool(req.middle_id and req.middle and req.middle.is_active)
        ceo_ok = bool(req.ceo_id and req.ceo and req.ceo.is_active)
        needs_refer = (
            status == State.ROUTE
            or (status in (State.MIDDLE, State.PURCHASE_MIDDLE) and not middle_ok)
            or (status == State.CEO and ((bool(req.middle_id) and not middle_ok) or not ceo_ok))
        )
        if needs_refer and (req.item_id or req.purchase):
            refer_fields = {
                "middle": forms.ModelChoiceField(
                    label="مدیر میانی جایگزین", required=True,
                    queryset=active_users(Role.MIDDLE).exclude(pk=req.requester_id),
                    initial=req.middle_id or req.requester.supervisor_id,
                ),
                "reason": required_reason(),
            }
            if not req.purchase:
                refer_fields["policy"] = forms.ChoiceField(
                    label="مسیر تأیید",
                    choices=[(ApprovalPolicy.MIDDLE, "فقط مدیر میانی"),
                             (ApprovalPolicy.BOTH, "مدیر میانی و سپس مدیرعامل")],
                    initial=req.policy or ApprovalPolicy.MIDDLE,
                )
            actions["refer"] = ("ارجاع مجدد به تأییدکننده", refer_fields)
        if status == State.FINANCE_PRICING and req.purchase:
            actions["submit_finance_price"] = (
                "ثبت برآورد قیمت، فروشنده و ارسال برای تأیید",
                _pricing_fields(req, include_middle=False),
            )
    from .purchasing import actions_for
    from .services import RESERVED_OPEN_STATES
    if user.can_post_inout and req.requester_id == user.pk:
        actions.clear()
    elif user.can_post_inout and req.item_id and status in RESERVED_OPEN_STATES and (not req.purchase or status == State.READY):
        actions["renew_reservation"] = ("تمدید یا ثبت رزرو", {})
        if req.reservation_active:
            actions["release_reservation"] = ("آزادسازی رزرو", {"reason": required_reason()})
        else:
            actions.pop("deliver", None)
    if (user.pk == req.requester_id or user.can_post_inout) and status not in (
        State.REJECTED, State.DELIVERED, State.FINANCE_FUNDED, State.PURCHASED, State.ARRIVED_WAREHOUSE
    ) and not req.purchase_receipt_document_id:
        actions["cancel_request"] = ("لغو درخواست", {"reason": required_reason()})
    actions.update(actions_for(req, user))
    if status == State.SPEC_REVIEW and user.pk == req.requester_id:
        actions["confirm_spec"] = ("تأیید مشخصات ارسال‌شده توسط انبار", {})
        actions["reject_spec"] = (
            "مشخصات مورد نظر من متفاوت است",
            {"requester_note": forms.CharField(
                label="مشخصات مورد نظر شما",
                widget=forms.Textarea(attrs={"rows": 4}),
                help_text="مشخصات دلخواه خود را بنویسید تا برای انباردار ارسال شود.",
            )},
        )
    if status == State.SPLIT_REVIEW and user.pk == req.requester_id:
        actions["confirm_split"] = ("تأیید پیشنهاد تأمین موجودی و خرید مابقی", {})
        actions["reject_split"] = (
            "این پیشنهاد را نمی‌پذیرم و کالای دیگری می‌خواهم",
            {"requester_note": forms.CharField(
                label="توضیح یا مشخصات کالای مورد نظر شما",
                widget=forms.Textarea(attrs={"rows": 4}),
                help_text="توضیح دهید چه کالا یا مدل دیگری مد نظر دارید تا برای انباردار ارسال شود.",
            )},
        )
    for key in ("confirm_spec", "reject_spec", "confirm_split", "reject_split"):
        if key in actions:
            actions[key][1]["revision"] = forms.IntegerField(widget=forms.HiddenInput, initial=req.revision)
    from .custody import actions_for as custody_actions
    actions.update(custody_actions(req, user))
    if status == State.DELIVERED and user.pk == req.holder_id and not req.received_confirmed_at and not req.discrepancy:
        actions["confirm_delivery"] = ("تأیید دریافت کالا", {})
    if ((user.role == Role.MIDDLE and req.status == State.MIDDLE and req.middle_id == user.pk) or
            (user.role == Role.CEO and req.status == State.CEO and req.requester_id != user.pk and (not req.middle_id or req.middle.is_active))):
        actions["approve"] = ("تأیید", {"revision": forms.IntegerField(widget=forms.HiddenInput, initial=req.revision)})
        actions["reject"] = ("رد", {"revision": forms.IntegerField(widget=forms.HiddenInput, initial=req.revision), "reason": required_reason()})
    if user.role == Role.MIDDLE and req.status == State.PURCHASE_MIDDLE and req.middle_id == user.pk:
        actions["approve"] = ("تأیید درخواست خرید", {"revision": forms.IntegerField(widget=forms.HiddenInput, initial=req.revision)})
        actions["reject"] = ("رد درخواست خرید", {"revision": forms.IntegerField(widget=forms.HiddenInput, initial=req.revision), "reason": required_reason()})
    return actions


@login_required
@require_http_methods(["GET", "POST"])
def purchase_new_item(request, pk):
    req = get_object_or_404(GoodsRequest, pk=pk)
    user = request.user
    if not user.can_post_inout or req.requester_id == user.pk:
        raise PermissionDenied
    if not can_propose_supply(req):
        raise PermissionDenied
    form = NewPurchaseItemForm(
        request.POST if request.method == "POST" else None,
        instance=Item(**req.pending_item_data),
        pending_purchase_request_id=req.pk,
        initial={
            "purchase_quantity": req.purchase_quantity or req.requested_quantity,
            "final_price": req.estimated_price_toman,
            "vendor_name": req.vendor_name,
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            process(pk, user, "purchase_new_item", {**form.cleaned_data, "item_data": form.item_data()})
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, "پیشنهاد خرید برای متقاضی ارسال شد. کالا تا ثبت قطعی رسید در انبار ایجاد نمی‌شود.")
            return redirect("inventory:request_line", pk=pk)
    return render(request, "inventory/item_form.html", {
        "form": form,
        "title": "ایجاد کالای جدید و درخواست خرید",
        "purchase_request": req,
        "category_tree": list(Category.objects.values("id", "parent_id", "name")),
    })


def line_scope(user):
    scope = Q(requester=user) | Q(custodian=user) | Q(transfer_to=user)
    if user.role == Role.MIDDLE:
        scope |= Q(auditevent__actor=user, auditevent__kind__in=("approve", "reject")) | approvals(user)
    if user.role == Role.CEO:
        scope |= approvals(user) | Q(auditevent__actor=user, auditevent__kind__in=("approve", "reject", "referred"))
    if user.role == Role.FINANCE:
        scope |= Q(
            purchase=True,
            status__in=(
                State.FINANCE_PRICING, State.CEO, State.FINANCE_CHAT, State.FINANCE_WAIT,
                State.FINANCE_FUNDED, State.PURCHASED, State.ARRIVED_WAREHOUSE,
                State.READY, State.DELIVERED, State.REJECTED,
            ),
        ) | Q(finance=user)
    return GoodsRequest.objects.all() if user.can_post_inout else GoodsRequest.objects.filter(scope).distinct()


def case_scope(user):
    if user.role not in OPERATIONAL:
        raise PermissionDenied
    return RequestCase.objects.filter(lines__in=line_scope(user)).distinct()


@login_required
@require_http_methods(["GET", "POST"])
def case_detail(request, pk):
    case = case_scope(request.user).filter(pk=pk).first()
    if case is None:
        if RequestCase.objects.filter(pk=pk).exists():
            raise PermissionDenied
        return detail(request, pk)
    if request.method == "POST":
        if not request.POST.get("line", "").isdecimal():
            raise PermissionDenied
        line = get_object_or_404(line_scope(request.user), case=case, pk=request.POST["line"])
        return detail(request, line.pk)
    return render(request, "inventory/request_case.html", context_for_case(case, request.user))


def supply_breakdown(req):
    if not (req.item_id or req.pending_item_data):
        return None
    if req.purchase:
        stock, purchase = Decimal("0"), req.quantity
    elif req.shortfall_quantity:
        stock, purchase = req.available_quantity, req.shortfall_quantity
    else:
        stock, purchase = req.quantity, Decimal("0")
    item = req.item if req.item_id else Item(**req.pending_item_data)
    return {
        "stock": stock, "purchase": purchase, "total": stock + purchase,
        "unit": item.get_unit_display(), "name": item.name,
    }


@login_required
@require_http_methods(["GET", "POST"])
def detail(request, pk):
    user = request.user
    req = get_object_or_404(line_scope(user), pk=pk)
    if user.role not in OPERATIONAL:
        raise PermissionDenied
    action = request.POST.get("action")
    allowed = fields_for(req, user)
    if request.method == "POST" and action not in allowed:
        raise PermissionDenied
    actions = []
    for key, (label, fields) in allowed.items():
        bound_data = request.POST if request.method == "POST" and action == key else None
        bound_files = request.FILES if request.method == "POST" and action == key else None
        form = (ReviewForm(bound_data, bound_files, req=req, auto_id=f"id_{key}_%s") if key == "review"
                else forms.Form(bound_data, bound_files, auto_id=f"id_{key}_%s"))
        form.fields.update(fields)
        if form.is_bound and form.is_valid():
            try:
                changed = process(pk, user, "match" if key == "review" else key, form.cleaned_data)
            except ValidationError as exc:
                form.add_error(None, exc)
            except PostingError as exc:
                form.add_error(None, exc.message)
            else:
                req.refresh_from_db()
                if key in ("review", "send_approvals") and req.status == State.ROUTE:
                    if not req.middle_id:
                        messages.warning(request, "درخواست ثبت شد، اما به مدیر میانی ارسال نشد؛ مدیر میانی فعال و واجد شرایط را انتخاب کنید.")
                    elif req.policy == ApprovalPolicy.BOTH and not req.ceo_id:
                        messages.warning(request, "درخواست ثبت شد، اما ارسال نشد؛ باید یک مدیرعامل فعال و واجد شرایط در سامانه وجود داشته باشد.")
                    else:
                        messages.warning(request, "درخواست ثبت شد، اما مسیر تأیید کامل نیست و ارسال نشده است.")
                else:
                    messages.info(request, "اقدام ثبت شد." if changed else "وضعیت سیاست خروج بررسی شد.")
                if key in ("upload_purchase_receipt", "confirm_delivery", "mark_purchased"):
                    return redirect("inventory:request_line", pk=pk)
                if req.case_id and case_scope(user).filter(pk=req.case_id).exists():
                    return redirect("inventory:request_detail", pk=req.case_id)
                return redirect("inventory:request_detail", pk=pk) if user.can_post_inout else redirect("inventory:requests_approvals")
        actions.append((key, label, form))
    review_data = {}
    if any(key == "review" for key, _, _ in actions):
        items = list(Item.objects.filter(is_active=True).select_related("balance"))
        reserved_map = reserved_quantities_map([it.pk for it in items], exclude_request_id=req.pk)
        item_stock_info = {}
        for it in items:
            stock_val = it.stock
            res_val = reserved_map.get(it.pk, Decimal("0"))
            free_val = max(Decimal("0"), stock_val - res_val)
            item_stock_info[it.pk] = {
                "unit": it.get_unit_display(),
                "stock": str(stock_val.normalize() if stock_val == stock_val.to_integral() else stock_val),
                "reserved": str(res_val.normalize() if res_val == res_val.to_integral() else res_val),
                "free": str(free_val.normalize() if free_val == free_val.to_integral() else free_val),
            }
        review_data = {
            "item_categories": {it.pk: it.category_id for it in items},
            "review_categories": list(Category.objects.filter(is_active=True).values("id", "parent_id", "name")),
            "item_stock_info": item_stock_info,
        }
    can_requester_chat = user.pk == req.requester_id or user.role == Role.STOREKEEPER
    show_finance_chat = can_finance_chat(req, user)
    can_receive_purchase = bool(
        user.can_post_inout
        and req.purchase
        and req.status in (State.PURCHASED, State.ARRIVED_WAREHOUSE)
        and not req.purchase_receipt_document_id
    )
    item_stock_summary = None
    item_reservations = []
    if req.item_id and user.role in (Role.STOREKEEPER, Role.CEO):
        total_stock = req.item.stock
        reserved_other = reserved_quantity_for(req.item_id, exclude_request_id=req.pk)
        free_stock = max(Decimal("0"), total_stock - reserved_other)
        item_reservations = list(active_reservations_for(req.item_id, exclude_request_id=req.pk))
        item_stock_summary = {
            "total": total_stock,
            "reserved": reserved_other,
            "free": free_stock,
            "has_warning": reserved_other > 0 and free_stock < req.quantity and req.status != State.DELIVERED,
        }
    from .return_views import custody_totals
    return render(request, "inventory/workflow_detail.html", {
        "remaining": custody_totals(req)[0] if req.status == State.DELIVERED else None,
        "req": req, "actions": actions, "history": req.auditevent_set.filter(visible=True).order_by("-at"),
        "show_item": user.can_post_inout or req.requester_id != user.pk or req.status in (State.SPEC_REVIEW, State.SPLIT_REVIEW),
        "can_requester_chat": can_requester_chat,
        "can_finance_chat": show_finance_chat,
        "can_receive_purchase": can_receive_purchase,
        "supply": supply_breakdown(req),
        "pending_item": Item(**req.pending_item_data) if req.pending_item_data else None,
        "requester_messages": req.requester_messages.select_related("sender").all() if can_requester_chat else [],
        "finance_messages": req.finance_messages.select_related("sender").all() if show_finance_chat else [],
        "item_stock_summary": item_stock_summary,
        "item_reservations": item_reservations,
        **review_data,
    })


@login_required
@require_http_methods(["POST"])
def request_chat_send(request, pk):
    user = request.user
    if user.role not in OPERATIONAL:
        raise PermissionDenied
    req = get_object_or_404(line_scope(user), pk=pk)
    if not (user.pk == req.requester_id or user.role == Role.STOREKEEPER):
        raise PermissionDenied
    text = (request.POST.get("message") or "").strip()
    if not text:
        messages.error(request, "متن پیام نمی‌تواند خالی باشد.")
    else:
        RequestChatMessage.objects.create(goods_request=req, sender=user, message=text)
        event(req, user, "request_chat_message", visible=False, text=text[:120])
    return redirect(f"{reverse('inventory:request_line', args=[req.pk])}#requester-chat")


@login_required
@require_http_methods(["POST"])
def finance_chat_send(request, pk):
    user = request.user
    if user.role not in (Role.STOREKEEPER, Role.FINANCE):
        raise PermissionDenied
    req = get_object_or_404(line_scope(user), pk=pk)
    try:
        process(pk, user, "finance_chat_send", {"message": request.POST.get("message")})
    except ValidationError as exc:
        messages.error(request, "؛ ".join(exc.messages))
    return redirect(f"{reverse('inventory:request_line', args=[req.pk])}#finance-chat")


@login_required
@require_http_methods(["POST"])
def confirm_delivery(request, pk):
    user = request.user
    if user.role not in OPERATIONAL:
        raise PermissionDenied
    req = get_object_or_404(line_scope(user), pk=pk)
    try:
        changed = process(pk, user, "confirm_delivery", {})
    except ValidationError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(
            request,
            "دریافت کالا با موفقیت تأیید شد." if changed else "دریافت این کالا قبلاً تأیید شده است.",
        )
    next_url = (request.POST.get("next") or "").strip()
    if next_url.startswith("/") and not next_url.startswith("//"):
        return redirect(next_url)
    return redirect("inventory:request_line", pk=pk)


class PurchaseReceiveForm(forms.Form):
    item = forms.ModelChoiceField(
        label="انتخاب کالا در سامانه انبار",
        queryset=Item.objects.filter(is_active=True).order_by("name"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    received_quantity = forms.DecimalField(
        label="تعداد / مقدار واردشده به انبار",
        min_value=Decimal("0.001"), max_digits=14, decimal_places=3,
        widget=forms.NumberInput(attrs={"class": "form-input", "dir": "ltr", "step": "any"}),
    )
    serial_numbers = forms.CharField(
        label="شماره سریال قطعه‌ها (برای کالای سریال‌دار، هر سریال در یک خط)",
        required=False,
        widget=forms.Textarea(attrs={"class": "form-input", "rows": 4, "dir": "ltr"}),
    )


@login_required
@require_http_methods(["GET", "POST"])
def purchase_receive(request, pk):
    user = request.user
    if not user.can_post_inout:
        raise PermissionDenied
    req = get_object_or_404(GoodsRequest.objects.select_related("case", "requester", "item"), pk=pk)
    if user.pk == req.requester_id:
        raise PermissionDenied
    if not req.purchase or req.status not in (State.PURCHASED, State.ARRIVED_WAREHOUSE) or req.purchase_receipt_document_id:
        messages.info(request, "این درخواست در مرحله ثبت ورود کالای خریداری‌شده نیست.")
        return redirect("inventory:request_line", pk=req.pk)

    pending_item = Item(**req.pending_item_data) if req.pending_item_data else None
    form = PurchaseReceiveForm(
        request.POST if request.method == "POST" else None,
        initial={"received_quantity": req.purchase_quantity or req.quantity, "item": req.item_id},
    )
    form.fields["item"].queryset = Item.objects.filter(is_active=True, pk=req.item_id)
    if pending_item:
        form.fields.pop("item")
        form.fields["received_quantity"].disabled = True
    if request.method == "POST" and form.is_valid():
        try:
            _, doc = receive_purchase_to_warehouse(
                req.pk,
                user,
                item=form.cleaned_data.get("item"),
                quantity=form.cleaned_data["received_quantity"],
                serial_numbers=form.cleaned_data.get("serial_numbers", ""),
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        except PostingError as exc:
            for msg in exc.all_messages():
                form.add_error(None, msg)
        else:
            messages.success(
                request,
                f"سند ورود {doc.number} ثبت قطعی شد و درخواست به مرحله «آماده تحویل» منتقل گردید.",
            )
            return redirect("inventory:request_line", pk=req.pk)

    serial_item_ids = list(
        Item.objects.filter(pk=req.item_id, is_active=True, tracking_mode="serial").values_list("pk", flat=True)
    )
    return render(request, "inventory/purchase_receive.html", {
        "req": req,
        "form": form,
        "serial_item_ids": serial_item_ids,
        "pending_item": pending_item,
    })


@login_required
def finance_commitments(request):
    user = request.user
    if user.role not in (Role.FINANCE, Role.CEO, Role.STOREKEEPER):
        raise PermissionDenied
    status_filter = (request.GET.get("status") or "all").strip()
    query = (request.GET.get("q") or "").strip()

    finance_states = (
        State.FINANCE_PRICING,
        State.CEO,
        State.FINANCE_CHAT,
        State.FINANCE_WAIT,
        State.FINANCE_FUNDED,
        State.PURCHASED,
        State.ARRIVED_WAREHOUSE,
        State.READY,
        State.DELIVERED,
        State.REJECTED,
    )
    base_qs = (
        GoodsRequest.objects.filter(purchase=True, status__in=finance_states)
        .filter(Q(estimated_price_toman__isnull=False) | Q(status__in=(State.FINANCE_CHAT, State.FINANCE_WAIT, State.FINANCE_FUNDED, State.PURCHASED)))
        .select_related("case__project", "requester", "finance", "item").prefetch_related("payments")
        .order_by("-pk")
    )

    all_rows = list(base_qs)
    summary = {
        "paid_total": Decimal("0"), "invoice_total": Decimal("0"),
        "review_count": 0, "review_total": Decimal("0"),
        "wait_count": 0, "wait_total": Decimal("0"),
        "funded_count": 0, "funded_total": Decimal("0"),
        "rejected_count": 0, "rejected_total": Decimal("0"),
    }
    for row in all_rows:
        amount = row.approved_amount or row.estimated_price_toman or Decimal("0")
        summary["paid_total"] += row.paid_amount
        summary["invoice_total"] += row.actual_price_toman or 0
        if row.status == State.FINANCE_CHAT:
            summary["review_count"] += 1
            summary["review_total"] += amount
        elif row.status == State.FINANCE_WAIT:
            summary["wait_count"] += 1
            summary["wait_total"] += amount
        elif row.status in (State.FINANCE_FUNDED, State.PURCHASED, State.ARRIVED_WAREHOUSE, State.READY, State.DELIVERED):
            summary["funded_count"] += 1
            summary["funded_total"] += row.funded_amount or 0
        elif row.status == State.REJECTED:
            summary["rejected_count"] += 1
            summary["rejected_total"] += amount

    qs = base_qs
    if status_filter == "review":
        qs = qs.filter(status=State.FINANCE_CHAT)
    elif status_filter == "wait":
        qs = qs.filter(status=State.FINANCE_WAIT)
    elif status_filter == "funded":
        qs = qs.filter(status__in=(State.FINANCE_FUNDED, State.PURCHASED, State.ARRIVED_WAREHOUSE, State.READY, State.DELIVERED))
    elif status_filter == "rejected":
        qs = qs.filter(status=State.REJECTED)
    if query:
        qs = qs.filter(
            Q(description__icontains=query)
            | Q(vendor_name__icontains=query)
            | Q(payment_method__icontains=query)
            | Q(requester__first_name__icontains=query)
            | Q(requester__last_name__icontains=query)
            | Q(case__project__name__icontains=query)
        )
    rows = list(qs)
    return render(request, "inventory/finance_commitments.html", {
        "rows": rows,
        "summary": summary,
        "status_filter": status_filter,
        "query": query,
    })


def context_for_case(case, user):
    internal = user.role in (Role.CEO, Role.STOREKEEPER)
    permitted = set(line_scope(user).filter(case=case).values_list("pk", flat=True))
    rows = list(case.lines.filter(pk__in=permitted).select_related("item", "document").order_by("position"))
    closed = (State.DELIVERED, State.REJECTED, State.PURCHASED)
    for row in rows:
        row.can_open = row.pk in permitted
        row.serials = []
        doc = getattr(row, "document", None)
        if doc and doc.status == DocumentStatus.POSTED and row.status == State.DELIVERED:
            row.serials = [unit.serial_number or unit.internal_id for unit in doc.units_issued.order_by("internal_id")]
    unfinished = any(row.status not in closed for row in rows)
    status = "در حال بررسی" if unfinished else "تحویل شد" if all(row.status == State.DELIVERED for row in rows) else "تعیین تکلیف شد"
    spec_history = (
        AuditEvent.objects.filter(goods_request__in=rows, kind__in=SPEC_HISTORY_KINDS)
        .select_related("actor")
        .order_by("pk")
    )
    return {
        "case": case,
        "rows": rows,
        "internal": internal,
        "status": status,
        "unfinished": unfinished,
        "spec_history": spec_history,
    }


def signature_slots(rows, internal=False):
    snapshots = AuditEvent.objects.filter(goods_request__in=rows, signature_png__isnull=False).order_by("pk")
    by_line = {row.pk: row for row in rows}
    slots = {name: {} for name in ("متقاضی", "سرپرست اجرایی", "مدیر عامل", "مدیر مالی", "انباردار")}
    labels = {"requested": "ارسال درخواست", "approve": "تأیید", "delivered": "تحویل قطعی",
              "matched": "بررسی انبار", "converted_to_purchase": "بررسی انبار و ارجاع به خرید",
              "sent_for_approval": "ارسال برای مجوز",
              "spec_sent": "ارسال مشخصات", "spec_confirmed": "تأیید مشخصات",
              "spec_rejected": "رد مشخصات",
              "split_proposed": "پیشنهاد تأمین جزئی", "split_confirmed": "تأیید پیشنهاد تأمین جزئی",
              "split_rejected": "رد پیشنهاد تأمین جزئی",
              "split_purchase_created": "ایجاد قلم خرید مابقی"}
    for snapshot in snapshots:
        row = by_line[snapshot.goods_request_id]
        stage = snapshot.details.get("stage")
        if snapshot.kind != "requested" and (snapshot.details.get("revision") != row.revision or
                (row.status != State.DELIVERED and not row.purchase and row.item and
                 row.policy_version != row.item.policy_version)):
            continue
        slot = ("متقاضی" if snapshot.kind in ("requested", "spec_confirmed", "spec_rejected") else
                ("مدیر عامل" if stage == State.CEO else "سرپرست اجرایی") if snapshot.kind == "approve" else
                ("مدیر مالی" if snapshot.actor and snapshot.actor.role == Role.FINANCE else "انباردار"))
        slots[slot].setdefault(snapshot.actor_id, {})[row.position, labels.get(snapshot.kind, snapshot.kind)] = snapshot
    result = []
    for title, actors in slots.items():
        for decisions in actors.values():
            groups = {}
            for (position, label), event in decisions.items():
                key = (event.signed_name, bytes(event.signature_png))
                groups.setdefault(key, []).append((position, label, event.at))
            for (name, image), actions in groups.items():
                result.append({"title": title, "name": "" if title == "مدیر عامل" and not internal else name,
                               "image": b64encode(image).decode("ascii"), "actions": actions})
    return result


@login_required
@never_cache
def print_case(request, pk):
    case = get_object_or_404(case_scope(request.user), pk=pk)
    context = context_for_case(case, request.user)
    rows = context["rows"]
    deliveries = {
        (line["document__goods_request_id"], line["item_id"]): line
        for line in DocumentLine.objects.filter(
            document__goods_request__in=[row.pk for row in rows if row.status == State.DELIVERED],
            document__status=DocumentStatus.POSTED, document__doc_type=DocumentType.ISSUE,
        ).order_by().values("document__goods_request_id", "item_id", "document__number", "document__date")
        .annotate(delivered_quantity=Sum("quantity"))
    }
    for row in rows:
        row.print_delivery = deliveries.get((row.pk, row.item_id))
    context.update(
        slots=signature_slots(rows, context["internal"]),
        company=getattr(settings, "WAREHOUSE_COMPANY_NAME", "شرکت"),
        prepared_at=timezone.now(),
        detailed=request.GET.get("details") == "1",
        serial_appendix=[row for row in rows if len(row.serials) > 2],
    )
    return render(request, "inventory/request_print.html", context)


@login_required
def notifications(request):
    if request.user.role not in OPERATIONAL:
        raise PermissionDenied
    rows = Notification.objects.filter(recipient=request.user).select_related("event").order_by("-pk")[:100]
    return render(request, "inventory/notifications.html", {"rows": rows})


class ProjectForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ("code", "name", "is_active")
        labels = {"code": "کد پروژه", "name": "نام پروژه"}

    def clean_code(self):
        code = (self.cleaned_data.get("code") or "").strip()
        if not code:
            raise ValidationError("کد پروژه الزامی است.")
        duplicate = Project.objects.filter(code__iexact=code)
        if self.instance.pk:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise ValidationError("پروژه دیگری با همین کد ثبت شده است.")
        return code

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise ValidationError("نام پروژه الزامی است.")
        return name


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def projects(request, pk=None):
    if request.user.role != Role.MIDDLE:
        raise PermissionDenied
    project = get_object_or_404(Project.objects.select_for_update(), pk=pk) if pk else None
    before = {"code": project.code, "name": project.name, "active": project.is_active} if project else None
    form = ProjectForm(request.POST if request.method == "POST" else None, instance=project)
    if form.is_valid():
        saved = form.save(commit=False)
        if project is None:
            saved.created_by = request.user
        saved.save()
        audit(request.user, "project_updated" if pk else "project_created", f"PROJECT-{saved.pk}",
              details={"before": before, "after": {"code": saved.code, "name": saved.name, "active": saved.is_active}})
        return redirect("inventory:projects")
    return render(request, "inventory/workflow_form.html", {"title": "پروژه‌ها", "form": form, "projects": Project.objects.order_by("name")})


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ("project", "name", "is_active")
        labels = {"project": "پروژه", "name": "نام تسک"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["project"].queryset = Project.objects.filter(is_active=True)
        self.fields["project"].empty_label = "— انتخاب پروژه —"

    def clean(self):
        data = super().clean()
        project, name = data.get("project"), (data.get("name") or "").strip()
        if name:
            data["name"] = name
            duplicate = Task.objects.filter(project=project, name__iexact=name)
            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                self.add_error("name", "تسکی با همین نام برای این پروژه ثبت شده است.")
        return data


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def tasks(request, pk=None):
    if request.user.role != Role.MIDDLE:
        raise PermissionDenied
    task = get_object_or_404(Task.objects.select_for_update(), pk=pk) if pk else None
    before = {"project": task.project_id, "name": task.name, "active": task.is_active} if task else None
    form = TaskForm(request.POST if request.method == "POST" else None, instance=task)
    if form.is_valid():
        saved = form.save(commit=False)
        if task is None:
            saved.created_by = request.user
        saved.save()
        audit(request.user, "task_updated" if pk else "task_created", f"TASK-{saved.pk}",
              details={"before": before, "after": {"project": saved.project_id, "name": saved.name, "active": saved.is_active}})
        return redirect("inventory:tasks")
    return render(request, "inventory/workflow_form.html", {
        "title": "تسک‌ها", "form": form,
        "tasks": Task.objects.select_related("project").order_by("project__name", "name"),
    })


class EventFilter(forms.Form):
    start = forms.DateTimeField(label="از تاریخ و ساعت", required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local"}))
    end = forms.DateTimeField(label="تا تاریخ و ساعت", required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local"}))
    kind = forms.CharField(label="نوع رویداد", required=False)
    actor = forms.CharField(label="نام کاربری", required=False)
    record = forms.CharField(label="شماره سند یا درخواست", required=False)

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["start"] > data["end"]:
            raise ValidationError("آغاز بازه باید قبل از پایان باشد.")
        return data


def safe_cell(value):
    value = str(value)
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value


@login_required
def events(request):
    if request.user.role != Role.CEO:
        raise PermissionDenied
    form = EventFilter(request.GET)
    rows = AuditEvent.objects.select_related("actor").order_by("-at", "-pk")
    if form.is_valid():
        for field, lookup in {"start": "at__gte", "end": "at__lte", "kind": "kind__iexact", "actor": "actor__username__iexact"}.items():
            if form.cleaned_data.get(field):
                rows = rows.filter(**{lookup: form.cleaned_data[field]})
        if record := form.cleaned_data.get("record"):
            query = Q(record__iexact=record)
            if record.upper().startswith("REQ-") and record[4:].isdigit() and len(record) <= 22:
                query |= Q(goods_request__case_id=int(record[4:]))
            rows = rows.filter(query)
        if "csv" in request.GET:
            response = HttpResponse("\ufeff", content_type="text/csv; charset=utf-8")
            response["Content-Disposition"] = 'attachment; filename="events.csv"'
            writer = csv.writer(response)
            writer.writerow(["زمان (آسیا/تهران)", "کاربر", "نوع", "شماره", "جزئیات"])
            for row in rows.iterator():
                writer.writerow(map(safe_cell, (timezone.localtime(row.at).isoformat(), row.actor.username if row.actor else "سامانه", row.kind, row.record, json.dumps(row.details, ensure_ascii=False))))
            return response
    else:
        rows = rows.none()
    return render(request, "inventory/events.html", {"form": form, "rows": rows[:200]})
