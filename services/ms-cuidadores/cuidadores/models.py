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


class PropuestaFijo(models.Model):
    """Datos con los que un padre registró a un fijo.

    Se guardan por padre para detectar que alguien registre la cédula de otra persona con un
    correo propio: recibiría la clave de la cuenta. Si difieren de los válidos, la propuesta
    queda en `CONFLICTO` hasta que el colegio la resuelva. `Cuidador` nunca guarda correo.
    """

    class Estado(models.TextChoices):
        VALIDA = "VALIDA", "Válida"
        CONFLICTO = "CONFLICTO", "En conflicto"
        DESCARTADA = "DESCARTADA", "Descartada"

    cuidador = models.ForeignKey(Cuidador, on_delete=models.CASCADE, related_name="propuestas")
    solicitada_por_perfil_id = models.PositiveBigIntegerField()
    nombres = models.CharField(max_length=100)
    apellidos = models.CharField(max_length=100)
    # Fernet. Se vacía al crear la cuenta o al descartar la propuesta.
    correo_cifrado = models.TextField(blank=True)
    # HMAC del correo: permite comparar después de borrarlo, sin poder leerlo.
    correo_huella = models.CharField(max_length=64)
    # Solo en CONFLICTO: el colegio la compara con la de `Cuidador`.
    foto_documento_key = models.CharField(max_length=255, blank=True)
    estado = models.CharField(max_length=10, choices=Estado.choices)
    registrada_en = models.DateTimeField(default=timezone.now)
    resuelta_por_id = models.PositiveBigIntegerField(null=True, blank=True)
    resuelta_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(estado__in=["VALIDA", "CONFLICTO", "DESCARTADA"]), name="ck_propuesta_estado"
            ),
            models.UniqueConstraint(
                fields=["cuidador", "solicitada_por_perfil_id"],
                condition=Q(estado="VALIDA"),
                name="uq_propuesta_valida",
            ),
            models.UniqueConstraint(
                fields=["cuidador", "solicitada_por_perfil_id"],
                condition=Q(estado="CONFLICTO"),
                name="uq_propuesta_conflicto",
            ),
        ]

    def __str__(self):
        return f"Propuesta {self.pk} ({self.estado})"


class AvisoPendiente(models.Model):
    """Aviso de revocación que todavía no llega a RabbitMQ (#116).

    Se guarda en la misma transacción que la revocación: si RabbitMQ está caído, la revocación no falla
    y el aviso espera aquí hasta que `enviar_avisos` lo publique. Al publicarse se borra.
    `cuerpo` es el evento en JSON, solo con ids: sin nombres, cédula ni correo.
    """

    class Cola(models.TextChoices):
        RETIROS = "retiros.revocaciones", "ms-retiros"

    cola = models.CharField(max_length=30, choices=Cola.choices)
    cuerpo = models.TextField()
    intentos = models.PositiveIntegerField(default=0)
    creado_en = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(cola__in=["retiros.revocaciones"]), name="ck_aviso_cola"),
        ]

    def __str__(self):
        return f"Aviso {self.pk} ({self.cola})"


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
