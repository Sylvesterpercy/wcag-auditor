# Generated migration for email token expiration

from django.db import migrations, models
from django.utils import timezone
from datetime import timedelta


def set_default_expiration(apps, schema_editor):
    """Set default expiration time for existing tokens (24 hours from now)"""
    EmailVerificationToken = apps.get_model('accounts', 'EmailVerificationToken')
    for token in EmailVerificationToken.objects.all():
        if not token.expires_at:
            token.expires_at = timezone.now() + timedelta(hours=24)
            token.save()


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='emailverificationtoken',
            name='expires_at',
            field=models.DateTimeField(default=timezone.now),
        ),
        migrations.RunPython(set_default_expiration),
    ]
