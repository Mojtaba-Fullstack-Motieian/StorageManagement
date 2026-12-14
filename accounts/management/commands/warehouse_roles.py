import getpass

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import Role, User
from inventory.workflow import audit


class Command(BaseCommand):
    help = "List unresolved legacy accounts or explicitly assign an operational role."

    def add_arguments(self, parser):
        parser.add_argument("--user")
        parser.add_argument("--role", choices=[Role.CEO, Role.STOREKEEPER, Role.MIDDLE, Role.EMPLOYEE])
        parser.add_argument("--supervisor")
        parser.add_argument("--reason")

    @transaction.atomic
    def handle(self, *args, **options):
        username, role, supervisor, reason = (options[key] for key in ("user", "role", "supervisor", "reason"))
        if not any((username, role, supervisor, reason)):
            for user in User.objects.filter(role__in=(Role.MANAGER, Role.VIEWER)).order_by("username"):
                self.stdout.write(f"{user.username}\t{user.role}\tactive={user.is_active}")
            return
        if not username or not role or not reason or not reason.strip():
            raise CommandError("--user, --role and --reason are required")
        if (role == Role.EMPLOYEE) != bool(supervisor):
            raise CommandError("Specify --supervisor for an employee only")
        user = User.objects.select_for_update().filter(username=username).first()
        if not user:
            raise CommandError("Account not found; provision it first")
        manager = None
        if supervisor:
            manager = User.objects.select_for_update().filter(username=supervisor, role=Role.MIDDLE, is_active=True).exclude(pk=user.pk).first()
            if not manager:
                raise CommandError("Supervisor must be a different active middle manager")
        before = {"role": user.role, "supervisor": user.supervisor_id}
        if user.role == Role.MIDDLE and role != Role.MIDDLE and user.subordinates.exists():
            raise CommandError("Transfer subordinates before changing this manager's role")
        user.role = role
        user.supervisor = manager
        user.save(update_fields=["role", "supervisor"])
        audit(None, "maintenance_role", f"USER-{user.pk}", details={
            "before": before, "after": {"role": role, "supervisor": user.supervisor_id},
            "reason": reason, "operator": getpass.getuser(),
        })
        self.stdout.write(self.style.SUCCESS(f"{user.username}: {role}"))
