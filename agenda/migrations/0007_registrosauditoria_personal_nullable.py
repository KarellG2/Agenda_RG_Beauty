from django.db import migrations, models
import django.db.models.deletion


def cambiar_nulabilidad(schema_editor, permite_nulos):
    vendor = schema_editor.connection.vendor
    if vendor == 'mysql':
        clausula = 'MODIFY id_personal INT NULL' if permite_nulos else 'MODIFY id_personal INT NOT NULL'
    elif vendor == 'postgresql':
        clausula = 'ALTER COLUMN id_personal DROP NOT NULL' if permite_nulos else 'ALTER COLUMN id_personal SET NOT NULL'
    else:
        raise NotImplementedError(f'Motor no compatible con la migración de auditoría: {vendor}')

    schema_editor.execute(f'ALTER TABLE registros_auditoria {clausula}')


def permitir_personal_nulo(apps, schema_editor):
    cambiar_nulabilidad(schema_editor, permite_nulos=True)


def exigir_personal(apps, schema_editor):
    cambiar_nulabilidad(schema_editor, permite_nulos=False)


class Migration(migrations.Migration):

    dependencies = [
        ('agenda', '0006_personal_password'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    permitir_personal_nulo,
                    reverse_code=exigir_personal,
                    atomic=False,
                ),
            ],
            state_operations=[
                migrations.AlterField(
                    model_name='registrosauditoria',
                    name='id_personal',
                    field=models.ForeignKey(
                        blank=True,
                        db_column='id_personal',
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='registros_auditoria',
                        to='agenda.personal',
                    ),
                ),
            ],
        ),
    ]
