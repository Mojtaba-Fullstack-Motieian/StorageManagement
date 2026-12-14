from django.contrib import admin

from .models import (
    Document,
    DocumentLine,
    DocumentLineUnit,
    DocumentSequence,
    Item,
    ItemBalance,
    ItemUnit,
    Project,
    StockLedgerEntry,
    Task,
)


class DocumentLineUnitInline(admin.TabularInline):
    model = DocumentLineUnit
    extra = 0


class DocumentLineInline(admin.TabularInline):
    model = DocumentLine
    extra = 0


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = ("name", "internal_code", "manufacturer_model_code", "unit", "tracking_mode", "is_active")
    list_filter = ("tracking_mode", "is_active", "unit")
    search_fields = ("name", "internal_code", "manufacturer_model_code")


@admin.register(ItemUnit)
class ItemUnitAdmin(admin.ModelAdmin):
    list_display = ("internal_id", "item", "serial_number", "status")
    list_filter = ("status", "item")
    search_fields = ("internal_id", "serial_number")


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("number", "doc_type", "date", "status", "created_by", "posted_at")
    list_filter = ("doc_type", "status")
    search_fields = ("number", "paper_number", "recipient_name")
    inlines = [DocumentLineInline]
    readonly_fields = ("posted_at", "posted_by")


@admin.register(StockLedgerEntry)
class StockLedgerEntryAdmin(admin.ModelAdmin):
    list_display = ("item", "quantity_delta", "balance_after", "document", "created_at")
    list_filter = ("document__doc_type",)
    search_fields = ("item__name", "document__number")


admin.site.register(ItemBalance)
admin.site.register(DocumentSequence)
admin.site.register(Project)
admin.site.register(Task)
