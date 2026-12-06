from django.apps.registry import Apps
from django.db import migrations, models
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

import allkirjakoguja.models


def fill_tokens(apps: Apps, _schema_editor: BaseDatabaseSchemaEditor) -> None:
    envelope_model = apps.get_model("allkirjakoguja", "Envelope")
    for envelope in envelope_model.objects.all():
        envelope.owner_token = allkirjakoguja.models.new_owner_token()
        envelope.save(update_fields=["owner_token"])


class Migration(migrations.Migration):
    dependencies = [("allkirjakoguja", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="envelope",
            name="owner_token",
            field=models.CharField(editable=False, max_length=64, null=True),
        ),
        migrations.RunPython(fill_tokens, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="envelope",
            name="owner_token",
            field=models.CharField(
                default=allkirjakoguja.models.new_owner_token, editable=False, max_length=64, unique=True
            ),
        ),
    ]
