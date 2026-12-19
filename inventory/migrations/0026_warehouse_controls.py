from datetime import timedelta
from django.utils import timezone
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def carry_forward(apps, schema_editor):
    alias = schema_editor.connection.alias
    requests = apps.get_model("inventory", "GoodsRequest").objects.using(alias)
    balances = apps.get_model("inventory", "ItemBalance").objects.using(alias)
    balances.filter(quantity=0).update(stock_value=0)
    free = dict(balances.values_list("item_id", "quantity"))
    expiry = timezone.now() + timedelta(days=getattr(settings, "WAREHOUSE_RESERVATION_DAYS", 7))
    states = ["route", "spec_review", "spec_confirmed", "split_review", "split_confirmed", "middle", "ceo", "ready"]
    candidates = requests.filter(
        models.Q(purchase=False, status__in=states)
        | models.Q(purchase=True, status="ready", purchase_receipt_document__isnull=False)
    ).order_by("created_at", "pk")
    for row in candidates.iterator():
        if free.get(row.item_id, 0) >= row.quantity and row.quantity <= row.requested_quantity:
            free[row.item_id] -= row.quantity
            requests.filter(pk=row.pk).update(reservation_expires_at=expiry)
    requests.filter(purchase=True, status__in=["finance_chat", "finance_wait", "finance_funded", "purchased",
                    "arrived_warehouse", "ready", "delivered"], estimated_price_toman__gt=0,
                    auditevent__kind="approve", auditevent__details__stage="ceo").update(
        approved_amount=models.F("estimated_price_toman")
    )


class Migration(migrations.Migration):

    dependencies = [
        ('inventory', '0025_purchase_finance_reservations_adjustments'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='documentline',
            name='total_cost',
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=24, null=True, verbose_name='بهای کل ردیف (تومان)'),
        ),
        migrations.AddField(
            model_name='goodsrequest',
            name='approved_amount',
            field=models.DecimalField(blank=True, decimal_places=0, max_digits=16, null=True),
        ),
        migrations.AddField(
            model_name='goodsrequest',
            name='confirmed_quantity',
            field=models.DecimalField(blank=True, decimal_places=3, max_digits=14, null=True),
        ),
        migrations.AddField(
            model_name='goodsrequest',
            name='custodian',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='custody', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='goodsrequest',
            name='discrepancy',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='goodsrequest',
            name='funded_amount',
            field=models.DecimalField(blank=True, decimal_places=0, max_digits=16, null=True),
        ),
        migrations.AddField(
            model_name='goodsrequest',
            name='proposed_item',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='inventory.item'),
        ),
        migrations.AddField(
            model_name='goodsrequest',
            name='proposed_item_confirmed',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='goodsrequest',
            name='reservation_expires_at',
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name='goodsrequest',
            name='settled_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='goodsrequest',
            name='transfer_to',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='itembalance',
            name='stock_value',
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=24, null=True, verbose_name='ارزش موجودی (تومان)'),
        ),
        migrations.AlterField(
            model_name='goodsrequest',
            name='purpose',
            field=models.CharField(blank=True, choices=[('loan', 'امانت'), ('project', 'نصب پروژه'), ('consume', 'مصرفی'), ('equipment', 'تجهیزات سازمانی')], default='', max_length=10, verbose_name='نوع استفاده'),
        ),
        migrations.CreateModel(
            name='Clearance',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('started_at', models.DateTimeField(auto_now_add=True)),
                ('employee', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='clearance', to=settings.AUTH_USER_MODEL)),
                ('finance', models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('manager', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('warehouse', models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name='CustodyUse',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('quantity', models.DecimalField(decimal_places=3, max_digits=14)),
                ('evidence', models.TextField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('decided_at', models.DateTimeField(null=True)),
                ('approved', models.BooleanField(null=True)),
                ('decided_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('request', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='uses', to='inventory.goodsrequest')),
                ('units', models.ManyToManyField(blank=True, related_name='uses', to='inventory.itemunit')),
            ],
            options={
                'constraints': [models.CheckConstraint(condition=models.Q(('quantity__gt', 0)), name='positive_custody_use')],
            },
        ),
        migrations.CreateModel(
            name='PurchasePayment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('amount', models.DecimalField(decimal_places=0, max_digits=16)),
                ('refund', models.BooleanField(default=False)),
                ('reference', models.CharField(max_length=100, unique=True)),
                ('recipient', models.CharField(max_length=200)),
                ('paid_on', models.DateField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('advance_holder', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='advances', to=settings.AUTH_USER_MODEL)),
                ('request', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payments', to='inventory.goodsrequest')),
            ],
            options={
                'constraints': [models.CheckConstraint(condition=models.Q(('amount__gt', 0)), name='positive_purchase_payment')],
            },
        ),
        migrations.RunPython(carry_forward, migrations.RunPython.noop),
    ]
