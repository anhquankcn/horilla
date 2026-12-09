from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("base", "0045_appfeature_biometric_pending"),
    ]

    operations = [
        migrations.AlterField(
            model_name="systemhealthlog",
            name="check_type",
            field=models.CharField(
                choices=[
                    ("prod_standby", "Prod → Standby Replication"),
                    ("sso_backup", "Backup SSO"),
                    ("attendance_gateway", "Đồng bộ máy chấm công"),
                ],
                max_length=30,
            ),
        ),
    ]
