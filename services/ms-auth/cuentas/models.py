"""Tablas de db_auth (docs/database-model.md): solo credenciales, sin datos civiles ni rol."""
from django.db import models
from django.db.models import Q
from django.utils import timezone


def normalizar_correo(correo: str) -> str:
    return correo.strip().lower()


class Usuario(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        ACTIVA = "ACTIVA", "Activa"
        BLOQUEADA = "BLOQUEADA", "Bloqueada"

    correo = models.EmailField(max_length=254, unique=True)
    password_hash = models.CharField(max_length=255)
    totp_secreto_cifrado = models.TextField(blank=True)
    totp_activo = models.BooleanField(default=False)
    # Último paso de 30 s aceptado: un código TOTP sirve una sola vez (RFC 6238, 5.2).
    totp_ultimo_paso = models.BigIntegerField(default=0)
    contrasena_temporal = models.BooleanField(default=False)
    expira_temporal = models.DateTimeField(null=True, blank=True)
    intentos_fallidos = models.PositiveSmallIntegerField(default=0)
    bloqueado_hasta = models.DateTimeField(null=True, blank=True)
    # Aparte del ingreso: fallar al reautenticarse no impide ingresar, ni al revés.
    reautenticaciones_fallidas = models.PositiveSmallIntegerField(default=0)
    reautenticacion_bloqueada_hasta = models.DateTimeField(null=True, blank=True)
    estado_cuenta = models.CharField(max_length=9, choices=Estado.choices, default=Estado.PENDIENTE)
    # Estado al que vuelve al desbloquearla. Sin él, un postulante sin aprobar quedaría ACTIVA.
    estado_previo = models.CharField(max_length=9, blank=True, default="")
    # Rol global, sin plantel. Solo lo pone el comando `crear_admin_sistema`, nunca una ruta HTTP.
    es_admin_sistema = models.BooleanField(default=False)
    # Plantel que postuló esta cuenta. Sin él, `ms-instituciones` podría activar o borrar otra.
    institucion_postulada_id = models.PositiveBigIntegerField(null=True, blank=True)
    creado_en = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["institucion_postulada_id"],
                condition=Q(institucion_postulada_id__isnull=False),
                name="uq_usuario_institucion_postulada",
            ),
            models.CheckConstraint(
                condition=Q(estado_cuenta__in=["PENDIENTE", "ACTIVA", "BLOQUEADA"]), name="ck_usuario_estado"
            ),
            models.CheckConstraint(
                condition=Q(estado_previo="") | Q(estado_cuenta="BLOQUEADA", estado_previo__in=["PENDIENTE", "ACTIVA"]),
                name="ck_usuario_estado_previo",
            ),
            models.CheckConstraint(
                condition=Q(es_admin_sistema=False) | Q(institucion_postulada_id__isnull=True),
                name="ck_usuario_admin_sin_plantel",
            ),
            models.CheckConstraint(
                condition=Q(contrasena_temporal=False) | Q(expira_temporal__isnull=False),
                name="ck_usuario_temporal_expira",
            ),
        ]

    def save(self, *args, **kwargs):
        self.correo = normalizar_correo(self.correo)
        super().save(*args, **kwargs)

    def __str__(self):
        # Sin correo: este texto puede terminar en un log.
        return f"Usuario {self.pk}"


class TokenRecuperacion(models.Model):
    usuario = models.ForeignKey(Usuario, on_delete=models.CASCADE, related_name="tokens_recuperacion")
    # SHA-256 del token: quien lea la base no puede usarlo.
    hash_token = models.CharField(max_length=64, unique=True)
    creado_en = models.DateTimeField(default=timezone.now)
    expira_en = models.DateTimeField()
    usado_en = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Token de recuperación {self.pk}"


class AvisoPendiente(models.Model):
    """`cuenta.bloqueada` que todavía no llega a RabbitMQ (#21).

    Se guarda en la misma transacción que el bloqueo. Si RabbitMQ está caído, el bloqueo no falla
    y el aviso espera aquí hasta que `enviar_avisos` lo publique. Al publicarse se borra.
    `cuerpo` es el evento en JSON, solo con ids: sin correo, clave ni cédula.
    """

    class Cola(models.TextChoices):
        RETIROS = "retiros.revocaciones", "ms-retiros"

    cola = models.CharField(max_length=30, choices=Cola.choices)
    cuerpo = models.TextField()
    intentos = models.PositiveIntegerField(default=0)
    creado_en = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(cola="retiros.revocaciones"), name="ck_aviso_bloqueo_cola"),
        ]

    def __str__(self):
        return f"Aviso {self.pk}"
