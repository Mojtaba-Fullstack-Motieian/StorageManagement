import csv
import json
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django.views.decorators.cache import never_cache
from django.conf import settings
from django.forms import formset_factory
from base64 import b64encode

from accounts.models import Role, User
from .forms import JalaliDateField
from .models import ApprovalPolicy, AuditEvent, Category, DocumentLine, DocumentStatus, DocumentType, GoodsRequest, Item, ItemUnit, ItemUnitStatus, Notification, Project, RequestCase, RequestStatus as State, Task, Unit, unit_allows_decimal
from .services import PostingError
from .workflow import active_users, audit, event, process


OPERATIONAL = (Role.EMPLOYEE, Role.MIDDLE, Role.CEO, Role.STOREKEEPER)
SPEC_HISTORY_KINDS = ("matched", "spec_sent", "spec_confirmed", "spec_rejected",
                      "split_proposed", "split_confirmed", "split_rejected")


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
    decision = forms.ChoiceField(
        label="اقدام برای این قلم",
        choices=(("match", "بررسی و ارسال برای متقاضی"), ("purchase", "درخواست خرید")),
        widget=forms.RadioSelect,
    )
    item = forms.ModelChoiceField(label="کالای مرتبط", queryset=Item.objects.none(), required=False)
    quantity = forms.DecimalField(label="مقدار", min_value=Decimal(".001"), max_digits=14, decimal_places=3, required=False)
    middle = forms.ModelChoiceField(label="مدیر میانی", queryset=User.objects.none(), required=False)
    reason = forms.CharField(label="دلیل", max_length=500, required=False)

    def __init__(self, *args, req, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["item"].queryset = Item.objects.filter(is_active=True)
        self.fields["middle"].queryset = active_users(Role.MIDDLE).exclude(pk=req.requester_id)
        self.fields["item"].initial = req.item_id
        self.fields["quantity"].initial = req.quantity
        self.fields["middle"].initial = req.middle_id or req.requester.supervisor_id

    def clean(self):
        data = super().clean()
        if self.is_bound and len(self.data.getlist("decision")) != 1:
            self.add_error("decision", "دقیقاً یک اقدام را انتخاب کنید.")
        if data.get("decision") == "match":
            if not data.get("item"):
                self.add_error("item", "کالای مرتبط را انتخاب کنید.")
        elif data.get("decision") == "purchase":
            if not data.get("reason", "").strip():
                self.add_error("reason", "دلیل درخواست خرید را وارد کنید.")
            data["item"] = None
            data["quantity"] = None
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
        if not actor.signature_png:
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
    if user.role == Role.MIDDLE:
        return Q(middle=user, status__in=(State.PURCHASE_MIDDLE, State.MIDDLE))
    if user.role == Role.CEO:
        return Q(status=State.CEO, middle__is_active=True) & ~Q(requester=user)
    raise PermissionDenied


def route_issues():
    return (
        Q(status=State.ROUTE)
        | Q(status__in=(State.MIDDLE, State.PURCHASE_MIDDLE, State.CEO), middle__is_active=False)
        | Q(status=State.CEO, ceo__is_active=False)
    )


@login_required
def queue(request, mode):
    user = request.user
    if mode == "mine" and user.role in OPERATIONAL:
        query, title = Q(requester=user), "درخواست‌های من"
    elif mode == "approvals":
        query, title = approvals(user), "تأییدهای منتظر من"
    elif mode in ("new", "ready") and user.can_post_inout:
        query, title = ((Q(status__in=(State.NEW, State.SPEC_DRAFT, State.SPEC_REJECTED, State.SPEC_CONFIRMED,
                                       State.SPLIT_REJECTED, State.SPLIT_CONFIRMED)) | route_issues(), "درخواست‌های جدید، تبادل مشخصات و تعیین مسیر")
                        if mode == "new" else (Q(status=State.READY), "آماده تحویل"))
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
    return render(request, "inventory/workflow_list.html", {"title": title, "rows": rows, "mode": mode})


def fields_for(req, user):
    actions = {}
    required_reason = lambda: forms.CharField(label="دلیل", max_length=500)
    status = req.status
    if user.can_post_inout:
        if status in (State.NEW, State.ROUTE) or (
            status == State.SPEC_REJECTED and not req.purchase
        ) or status == State.SPLIT_REJECTED:
            actions["review"] = ("تعیین مسیر بررسی یا خرید", {})
        if status == State.SPEC_DRAFT or (status == State.SPEC_REJECTED and req.purchase):
            actions["send_spec"] = (
                "ارسال مشخصات به متقاضی",
                {"spec_text": forms.CharField(
                    label="مشخصات کالا برای متقاضی",
                    widget=forms.Textarea(attrs={"rows": 4}),
                    help_text="مشخصات دقیق کالای مورد نظر را بدون محدودیت طول بنویسید.",
                )},
            )
        if status in (State.SPEC_CONFIRMED, State.SPLIT_CONFIRMED):
            actions["send_approvals"] = (
                "ارسال برای دریافت مجوز",
                {
                    "middle": forms.ModelChoiceField(
                        label="مدیر میانی", required=False,
                        queryset=active_users(Role.MIDDLE).exclude(pk=req.requester_id),
                        initial=req.middle_id or req.requester.supervisor_id,
                    ),
                },
            )
        if status == State.READY:
            units = {"units": forms.ModelMultipleChoiceField(
                label="انتخاب قطعات و شماره سریال برای تحویل",
                queryset=ItemUnit.objects.filter(item=req.item, status=ItemUnitStatus.IN_STOCK),
                widget=forms.CheckboxSelectMultiple,
                help_text="به تعداد تأییدشده، قطعات قابل تحویل را انتخاب کنید؛ شماره سریال پس از ثبت تحویل در فرم چاپی درج می‌شود.",
            )} if req.item.is_serial_tracked else {}
            actions["deliver"] = ("ثبت قطعی تحویل", units)
            actions["refresh"] = ("بازبینی سیاست کالا", {})
        middle_ok = bool(req.middle_id and req.middle and req.middle.is_active)
        ceo_ok = bool(req.ceo_id and req.ceo and req.ceo.is_active)
        needs_refer = (
            status == State.ROUTE
            or (status in (State.MIDDLE, State.PURCHASE_MIDDLE) and not middle_ok)
            or (status == State.CEO and (not middle_ok or not ceo_ok))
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
        if status == State.PURCHASED and req.purchase:
            actions["upload_purchase_receipt"] = ("ثبت تصویر رسید خرید", {
                "purchase_receipt_image": forms.FileField(
                    label="تصویر رسید خرید (PNG / JPG / PDF)",
                    required=True,
                    widget=forms.ClearableFileInput(attrs={"accept": "image/*,.pdf"}),
                )
            })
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
    if ((user.role == Role.MIDDLE and req.status == State.MIDDLE and req.middle_id == user.pk) or
            (user.role == Role.CEO and req.status == State.CEO and req.requester_id != user.pk and req.middle_id and req.middle.is_active)):
        actions["approve"] = ("تأیید", {"revision": forms.IntegerField(widget=forms.HiddenInput, initial=req.revision)})
        actions["reject"] = ("رد", {"revision": forms.IntegerField(widget=forms.HiddenInput, initial=req.revision), "reason": required_reason()})
    if user.role == Role.MIDDLE and req.status == State.PURCHASE_MIDDLE and req.middle_id == user.pk:
        actions["approve"] = ("تأیید درخواست خرید", {"revision": forms.IntegerField(widget=forms.HiddenInput, initial=req.revision)})
        actions["reject"] = ("رد درخواست خرید", {"revision": forms.IntegerField(widget=forms.HiddenInput, initial=req.revision), "reason": required_reason()})
    return actions


def line_scope(user):
    scope = Q(requester=user)
    if user.role == Role.MIDDLE:
        scope |= Q(auditevent__actor=user, auditevent__kind__in=("approve", "reject")) | approvals(user)
    if user.role == Role.CEO:
        scope |= approvals(user) | Q(auditevent__actor=user, auditevent__kind__in=("approve", "reject", "referred"))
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
                changed = process(pk, user, form.cleaned_data["decision"] if key == "review" else key, form.cleaned_data)
            except ValidationError as exc:
                form.add_error(None, exc)
            except PostingError as exc:
                form.add_error(None, exc.message)
            else:
                req.refresh_from_db()
                if key == "review" and req.status == State.ROUTE:
                    if not req.middle_id:
                        messages.warning(request, "درخواست ثبت شد، اما به مدیر میانی ارسال نشد؛ مدیر میانی فعال و واجد شرایط را انتخاب کنید.")
                    elif req.policy == ApprovalPolicy.BOTH and not req.ceo_id:
                        messages.warning(request, "درخواست ثبت شد، اما ارسال نشد؛ باید یک مدیرعامل فعال و واجد شرایط در سامانه وجود داشته باشد.")
                    else:
                        messages.warning(request, "درخواست ثبت شد، اما مسیر تأیید کامل نیست و ارسال نشده است.")
                else:
                    messages.info(request, "اقدام ثبت شد." if changed else "وضعیت سیاست خروج بررسی شد.")
                if req.case_id and case_scope(user).filter(pk=req.case_id).exists():
                    return redirect("inventory:request_detail", pk=req.case_id)
                return redirect("inventory:request_detail", pk=pk) if user.can_post_inout else redirect("inventory:requests_approvals")
        actions.append((key, label, form))
    review_data = {}
    if any(key == "review" for key, _, _ in actions):
        items = list(Item.objects.filter(is_active=True).values_list("pk", "item_class", "category_id"))
        review_data = {
            "item_classes": {pk: kind for pk, kind, _ in items},
            "item_categories": {pk: category for pk, _, category in items},
            "review_categories": list(Category.objects.filter(is_active=True).values("id", "parent_id", "name")),
        }
    return render(request, "inventory/workflow_detail.html", {
        "req": req, "actions": actions, "history": req.auditevent_set.filter(visible=True).order_by("-at"),
        "show_item": user.can_post_inout or req.requester_id != user.pk,
        **review_data,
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
    slots = {name: {} for name in ("متقاضی", "سرپرست اجرایی", "مدیر عامل", "انباردار")}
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
                ("مدیر عامل" if stage == State.CEO else "سرپرست اجرایی") if snapshot.kind == "approve" else "انباردار")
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
