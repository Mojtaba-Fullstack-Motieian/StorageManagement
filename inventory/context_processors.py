from accounts.models import Role
from .models import DocumentType


def navigation(request):
    user = request.user
    links = []
    if user.is_authenticated and user.role in (Role.EMPLOYEE, Role.MIDDLE, Role.CEO, Role.STOREKEEPER, Role.FINANCE):
        links.extend([("inventory:request_create", "درخواست کالا"), ("inventory:requests_mine", "درخواست‌های من")])
        links.append(("inventory:holdings", "کالاهای تحویلی من"))
        links.append(("inventory:notifications", "اعلان‌ها"))
        if user.role in (Role.CEO, Role.MIDDLE, Role.FINANCE, Role.STOREKEEPER):
            links.append(("inventory:clearances", "تسویه پرسنل"))
        if user.can_manage_users:
            links.append(("inventory:requests_approvals", "تأییدهای منتظر من"))
            links.append(("accounts:user_list", "مدیران میانی" if user.role == Role.CEO else "کاربران زیرمجموعه"))
        if user.role == Role.FINANCE:
            links.append(("inventory:requests_approvals", "درخواست‌های خرید مالی"))
            links.append(("inventory:finance_commitments", "تعهدات مالی"))
        if user.role == Role.MIDDLE:
            links.extend([("inventory:projects", "پروژه‌ها"), ("inventory:tasks", "تسک‌ها")])
        if user.role == Role.CEO:
            links.extend([("inventory:adjustment_list", "اصلاح موجودی"),
                          ("inventory:finance_commitments", "تعهدات مالی"),
                          ("inventory:item_search", "جست‌وجوی پیشرفته"), ("inventory:report_stock", "موجودی"),
                          ("inventory:report_movements", "گردش انبار"), ("inventory:events", "گزارش رویدادها")])
        if user.can_post_inout:
            links.append(("inventory:return_queue", "مرجوعی‌ها"))
            links.extend([("inventory:requests_new", "کارتابل انبار"), ("inventory:requests_ready", "آماده تحویل"),
                          ("inventory:finance_commitments", "تعهدات مالی"),
                          ("inventory:document_list", "ثبت ورود و خروج"),
                          ("inventory:adjustment_list", "اصلاح موجودی"),
                          ("inventory:item_list", "کالاها"),
                          ("inventory:item_search", "جست‌وجوی پیشرفته"),
                          ("inventory:categories", "دسته‌بندی کالاها"),
                          ("inventory:units", "واحدهای شمارش"),
                          ("inventory:report_stock", "موجودی"), ("inventory:report_movements", "گردش انبار")])
            links.remove(("inventory:notifications", "اعلان‌ها"))
            links.insert(links.index(("inventory:requests_ready", "آماده تحویل")) + 1,
                         ("inventory:notifications", "اعلان‌ها"))
    return {"DOC_TYPES": DocumentType, "NAV_LINKS": links}
