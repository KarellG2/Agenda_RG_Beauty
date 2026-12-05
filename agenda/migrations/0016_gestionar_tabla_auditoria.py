from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('agenda', '0015_porcentaje_abono_configurable'),
    ]

    operations = [
        # La tabla ya existe desde 0001. Estas opciones solo afectan al ORM.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterModelOptions(name='registrosauditoria', options={}),
                migrations.AlterField(
                    model_name='registrosauditoria',
                    name='accion',
                    field=models.TextField(max_length=255),
                ),
                migrations.AlterField(
                    model_name='registrosauditoria',
                    name='fecha',
                    field=models.DateTimeField(auto_now_add=True),
                ),
            ],
        ),
    ]
