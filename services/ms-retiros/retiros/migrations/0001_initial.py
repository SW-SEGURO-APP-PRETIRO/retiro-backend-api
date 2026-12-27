
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
    ]

    operations = [
        migrations.CreateModel(
            name='SesionSalida',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('institucion_id', models.PositiveBigIntegerField()),
                ('cuidador_id', models.PositiveBigIntegerField()),
                ('inicia_en', models.DateTimeField(default=django.utils.timezone.now)),
                ('expira_en', models.DateTimeField()),
                ('rotacion_actual', models.PositiveIntegerField(default=1)),
                ('estado', models.CharField(choices=[('VIGENTE', 'Vigente'), ('EXPIRADA', 'Expirada'), ('ANULADA', 'Anulada')], default='VIGENTE', max_length=8)),
            ],
            options={
                'indexes': [models.Index(fields=['institucion_id', 'cuidador_id', 'estado'], name='ix_sesion_inst_cuid_estado')],
                'constraints': [models.CheckConstraint(condition=models.Q(('estado__in', ['VIGENTE', 'EXPIRADA', 'ANULADA'])), name='ck_sesion_estado')],
            },
        ),
        migrations.CreateModel(
            name='PaseQR',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('institucion_id', models.PositiveBigIntegerField()),
                ('cuidador_id', models.PositiveBigIntegerField()),
                ('tipo', models.CharField(choices=[('ESTATICO', 'Estático (cuidador temporal)'), ('DINAMICO', 'Dinámico (sesión de salida)')], max_length=8)),
                ('hash_token', models.CharField(max_length=64, unique=True)),
                ('numero_rotacion', models.PositiveIntegerField(default=0)),
                ('creado_en', models.DateTimeField(default=django.utils.timezone.now)),
                ('expira_en', models.DateTimeField()),
                ('usado_en', models.DateTimeField(blank=True, null=True)),
                ('ultimo_dia_consumido', models.DateField(blank=True, null=True)),
                ('estado', models.CharField(choices=[('VIGENTE', 'Vigente'), ('USADO', 'Usado'), ('EXPIRADO', 'Expirado'), ('ANULADO', 'Anulado')], default='VIGENTE', max_length=8)),
                ('firma_hmac', models.CharField(blank=True, max_length=64)),
                ('sesion', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='pases', to='retiros.sesionsalida')),
            ],
        ),
        migrations.CreateModel(
            name='PaseEstudiante',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('institucion_id', models.PositiveBigIntegerField()),
                ('estudiante_id', models.PositiveBigIntegerField()),
                ('autorizacion_id', models.PositiveBigIntegerField()),
                ('retirado_en', models.DateTimeField(blank=True, null=True)),
                ('pase', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='estudiantes', to='retiros.paseqr')),
            ],
            options={
                'indexes': [models.Index(fields=['institucion_id', 'autorizacion_id'], name='ix_pase_est_inst_autoriz')],
                'constraints': [models.UniqueConstraint(fields=('pase', 'estudiante_id'), name='uq_pase_estudiante')],
            },
        ),
        migrations.CreateModel(
            name='Retiro',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('institucion_id', models.PositiveBigIntegerField()),
                ('guardia_perfil_id', models.PositiveBigIntegerField()),
                ('puerta_id', models.PositiveBigIntegerField()),
                ('estudiante_id', models.PositiveBigIntegerField()),
                ('foto_entrega_key', models.CharField(blank=True, max_length=255)),
                ('fecha_hora', models.DateTimeField(default=django.utils.timezone.now)),
                ('fecha_local', models.DateField()),
                ('pase', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='retiros', to='retiros.paseqr')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('pase', 'estudiante_id'), name='uq_retiro_pase_estudiante'), models.UniqueConstraint(fields=('institucion_id', 'estudiante_id', 'fecha_local'), name='uq_retiro_estudiante_dia')],
            },
        ),
        migrations.AddConstraint(
            model_name='paseqr',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('sesion__isnull', True), ('tipo', 'ESTATICO')), models.Q(('sesion__isnull', False), ('tipo', 'DINAMICO')), _connector='OR'), name='ck_pase_tipo_sesion'),
        ),
        migrations.AddConstraint(
            model_name='paseqr',
            constraint=models.CheckConstraint(condition=models.Q(('estado__in', ['VIGENTE', 'EXPIRADO', 'ANULADO']), models.Q(('estado', 'USADO'), ('tipo', 'DINAMICO'), ('usado_en__isnull', False)), _connector='OR'), name='ck_pase_estado'),
        ),
        migrations.AddConstraint(
            model_name='paseqr',
            constraint=models.CheckConstraint(condition=models.Q(('ultimo_dia_consumido__isnull', True), ('tipo', 'ESTATICO'), _connector='OR'), name='ck_pase_dia_consumido'),
        ),
        migrations.AddConstraint(
            model_name='paseqr',
            constraint=models.UniqueConstraint(condition=models.Q(('sesion__isnull', False)), fields=('sesion', 'numero_rotacion'), name='uq_pase_sesion_rotacion'),
        ),
        migrations.AddConstraint(
            model_name='paseqr',
            constraint=models.UniqueConstraint(condition=models.Q(('estado', 'VIGENTE'), ('tipo', 'ESTATICO')), fields=('institucion_id', 'cuidador_id'), name='uq_pase_estatico_vigente'),
        ),
    ]
