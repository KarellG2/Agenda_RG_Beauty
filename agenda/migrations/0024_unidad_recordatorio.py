from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('agenda', '0023_gmail_y_configuracion_correos')]

    operations = [
        migrations.RenameField(
            model_name='configuracioncorreos',
            old_name='horas_recordatorio',
            new_name='anticipacion_recordatorio',
        ),
        migrations.AddField(
            model_name='configuracioncorreos',
            name='unidad_recordatorio',
            field=models.CharField(choices=[('minutos', 'Minutos'), ('horas', 'Horas')], default='horas', max_length=7),
        ),
    ]
