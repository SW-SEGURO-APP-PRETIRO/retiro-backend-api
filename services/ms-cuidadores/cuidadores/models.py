"""Tablas de db_cuidadores (docs/database-model.md).

`institucion_id`, `estudiante_id` y los `*_perfil_id` son referencias a otros servicios:
no hay claves foráneas entre bases de datos.
"""
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from cuidadores.validadores import validar_cedula_ec


class Cuidador(models.Model):
    """Persona que puede retirar estudiantes. Sin correo ni teléfono, como pide el modelo."""

    class Tipo(models.TextChoices):
        FIJO = "FIJO", "Fijo"
        TEMPORAL = "TEMPORAL", "Temporal"

    institucion_id = models.PositiveBigIntegerField()
    tipo = models.CharField(max_length=8, choices=Tipo.choices)
    # En un fijo queda vacío hasta que el colegio lo aprueba y se crean su cuenta y perfil.
    perfil_id = models.PositiveBigIntegerField(null=True, blank=True)
    # Pase del propio padre: es FIJO, usa el perfil y la foto que cargó el colegio.
    es_titular = models.BooleanField(default=False)
    cedula = models.CharField(max_length=10, validators=[validar_cedula_ec])
    nombres = models.CharField(max_length=100)
    apellidos = models.CharField(max_length=100)
    # Clave del objeto cifrado, no la imagen. services.py la exige al registrar; después
    # puede quedar vacía porque la foto se borra cuando ya no hay autorizaciones.
    foto_documento_key = models.CharField(max_length=255, blank=True)
    creado_en = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(tipo__in=["FIJO", "TEMPORAL"]), name="ck_cuidador_tipo"),
            models.CheckConstraint(condition=~Q(cedula=""), name="ck_cuidador_cedula_obligatoria"),
            models.CheckConstraint(
                condition=Q(tipo="FIJO") | Q(perfil_id__isnull=True), name="ck_cuidador_temporal_sin_perfil"
            ),
            models.CheckConstraint(
                condition=Q(es_titular=False)
                | Q(tipo="FIJO", perfil_id__isnull=False, foto_documento_key=""),
                name="ck_cuidador_titular",
            ),
            models.UniqueConstraint(
                fields=["institucion_id", "cedula"],
                condition=Q(tipo="FIJO", es_titular=False),
                name="uq_cuidador_fijo_inst_cedula",
            ),
            models.UniqueConstraint(
                fields=["institucion_id", "perfil_id"],
                condition=Q(es_titular=True),
                name="uq_cuidador_titular_inst_perfil",
            ),
        ]
        indexes = [models.Index(fields=["institucion_id", "cedula"], name="ix_cuidador_inst_cedula")]

    def __str__(self):
        # Sin nombres ni cédula: este texto puede terminar en un log.
        return f"Cuidador {self.pk} ({self.tipo})"


class AutorizacionCuidador(models.Model):
    """Permiso de un cuidador para retirar a un estudiante. Sus reglas están en `autorizaciones.py`."""

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        APROBADA = "APROBADA", "Aprobada"
        # Nombres de docs/system-requirements.md: RECHAZADO es una solicitud de fijo no
        # aprobada y REVOCADO, un permiso cancelado. COMPLETADA la usa la retención de fotos
        # (docs/database-model.md): un temporal cuyo rango terminó.
        RECHAZADO = "RECHAZADO", "Rechazado"
        REVOCADO = "REVOCADO", "Revocado"
        COMPLETADA = "COMPLETADA", "Completada"

    institucion_id = models.PositiveBigIntegerField()
    cuidador = models.ForeignKey(Cuidador, on_delete=models.PROTECT, related_name="autorizaciones")
    estudiante_id = models.PositiveBigIntegerField()
    solicitada_por_perfil_id = models.PositiveBigIntegerField()
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.PENDIENTE)
    solicitada_en = models.DateTimeField(default=timezone.now)
    # Rango de 1 a 7 días, solo para TEMPORAL.
    fecha_inicio = models.DateField(null=True, blank=True)
    fecha_fin = models.DateField(null=True, blank=True)
    acceso_emitido_por_id = models.PositiveBigIntegerField(null=True, blank=True)
    acceso_emitido_en = models.DateTimeField(null=True, blank=True)
    revocada_por_id = models.PositiveBigIntegerField(null=True, blank=True)
    revocada_en = models.DateTimeField(null=True, blank=True)
    rechazada_por_id = models.PositiveBigIntegerField(null=True, blank=True)
    rechazada_en = models.DateTimeField(null=True, blank=True)
    consumida_en = models.DateTimeField(null=True, blank=True)
    motivo_rechazo = models.CharField(max_length=255, blank=True)
    firma_hmac = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(estado__in=["PENDIENTE", "APROBADA", "RECHAZADO", "REVOCADO", "COMPLETADA"]),
                name="ck_autorizacion_estado",
            ),
            models.CheckConstraint(
                condition=Q(fecha_inicio__isnull=True, fecha_fin__isnull=True)
                | Q(fecha_inicio__isnull=False, fecha_fin__isnull=False, fecha_fin__gte=F("fecha_inicio")),
                name="ck_autorizacion_rango",
            ),
            models.UniqueConstraint(
                fields=["cuidador", "estudiante_id"],
                condition=Q(estado__in=["PENDIENTE", "APROBADA"]),
                name="uq_autorizacion_viva",
            ),
        ]
        indexes = [
            models.Index(fields=["institucion_id", "estudiante_id", "estado"], name="ix_autoriz_inst_est_estado"),
        ]

    def __str__(self):
        return f"Autorización {self.pk} ({self.estado})"


class CorreoPendiente(models.Model):
    """Correo que el padre dio para el fijo, cifrado con Fernet.

    Solo existe hasta que se crea la cuenta del fijo: entonces se borra y el correo queda
    únicamente en `Usuario` (`db_auth`). `Cuidador` nunca guarda correo.
    """

    cuidador = models.OneToOneField(Cuidador, on_delete=models.CASCADE, related_name="correo_pendiente")
    correo_cifrado = models.TextField()
    registrado_en = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"Correo pendiente del cuidador {self.cuidador_id}"


class PersonaBloqueada(models.Model):
    """Persona que no puede retirar a un estudiante. Sus reglas llegan con BE-2.6."""

    institucion_id = models.PositiveBigIntegerField()
    estudiante_id = models.PositiveBigIntegerField()
    cedula = models.CharField(max_length=10, validators=[validar_cedula_ec])
    motivo = models.CharField(max_length=255)
    activa = models.BooleanField(default=True)
    registrada_por_id = models.PositiveBigIntegerField()
    registrada_en = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~Q(cedula=""), name="ck_bloqueada_cedula_obligatoria"),
            models.UniqueConstraint(
                fields=["institucion_id", "estudiante_id", "cedula"],
                condition=Q(activa=True),
                name="uq_bloqueada_activa",
            ),
        ]

    def __str__(self):
        return f"Persona bloqueada {self.pk}"
