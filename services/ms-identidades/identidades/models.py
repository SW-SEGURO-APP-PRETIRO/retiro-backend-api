"""Tablas de db_identidades (docs/database-model.md).

`usuario_id`, `institucion_id` y `puerta_id` son referencias a otros servicios: no
hay claves foráneas entre bases de datos.
"""
from django.core.exceptions import ValidationError
from django.db import models
from itertools import combinations

from django.db.models import F, Q
from django.utils import timezone

from shared.validadores import validar_cedula_ec

# Toda combinación válida de días: sin repetir, en orden y entre 1 y 7. La restricción de la
# base la usa para rechazar valores como "0,8" o "2,1" que no pasaron por clean().
DIAS_VALIDOS = [
    ",".join(str(dia) for dia in dias) for cantidad in range(1, 8) for dias in combinations(range(1, 8), cantidad)
]


class PerfilPersona(models.Model):
    """Datos civiles de un usuario con cuenta. El cuidador temporal no tiene perfil."""

    usuario_id = models.PositiveBigIntegerField(unique=True)
    cedula = models.CharField(max_length=10, unique=True, validators=[validar_cedula_ec])
    nombres = models.CharField(max_length=100)
    apellidos = models.CharField(max_length=100)
    telefono = models.CharField(max_length=15, blank=True)
    # Clave del objeto cifrado, no la imagen. Es obligatoria para PADRE: lo exige
    # services.py al dar de alta la membresía, porque el rol no vive en esta tabla.
    foto_documento_key = models.CharField(max_length=255, blank=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~Q(cedula=""), name="ck_perfil_cedula_obligatoria"),
        ]

    def __str__(self):
        # Sin nombres ni cédula: este texto puede terminar en un log.
        return f"Perfil {self.pk}"


class MembresiaInstitucion(models.Model):
    """Rol de una cuenta dentro de un plantel. ADMIN_SISTEMA es global y no tiene membresía."""

    class Rol(models.TextChoices):
        ADMIN_ESCOLAR = "ADMIN_ESCOLAR", "Administrador Escolar"
        PADRE = "PADRE", "Padre"
        GUARDIA = "GUARDIA", "Guardia"
        CUIDADOR_FIJO = "CUIDADOR_FIJO", "Cuidador Fijo"

    class Estado(models.TextChoices):
        ACTIVA = "ACTIVA", "Activa"
        INACTIVA = "INACTIVA", "Inactiva"

    usuario_id = models.PositiveBigIntegerField()
    institucion_id = models.PositiveBigIntegerField()
    rol = models.CharField(max_length=13, choices=Rol.choices)
    # Puerta y jornada: las cuatro columnas son obligatorias para GUARDIA y van vacías
    # en los demás roles. Un solo tramo, dentro del mismo día.
    puerta_id = models.PositiveBigIntegerField(null=True, blank=True)
    hora_inicio = models.TimeField(null=True, blank=True)
    hora_fin = models.TimeField(null=True, blank=True)
    # Días ISO separados por comas: 1 es lunes y 7 es domingo. Ejemplo: "1,2,3,4,5".
    dias_semana = models.CharField(max_length=13, blank=True, default="")
    estado = models.CharField(max_length=8, choices=Estado.choices, default=Estado.ACTIVA)
    asignada_en = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["usuario_id", "institucion_id", "rol"], name="uq_membresia_usuario_inst_rol"
            ),
            models.CheckConstraint(
                condition=Q(rol__in=["ADMIN_ESCOLAR", "PADRE", "GUARDIA", "CUIDADOR_FIJO"]),
                name="ck_membresia_rol",
            ),
            models.CheckConstraint(
                condition=Q(estado__in=["ACTIVA", "INACTIVA"]), name="ck_membresia_estado"
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        rol="GUARDIA",
                        puerta_id__isnull=False,
                        hora_inicio__isnull=False,
                        hora_fin__isnull=False,
                        hora_fin__gt=F("hora_inicio"),
                    )
                    & Q(dias_semana__in=DIAS_VALIDOS)
                )
                | (
                    Q(
                        puerta_id__isnull=True,
                        hora_inicio__isnull=True,
                        hora_fin__isnull=True,
                        dias_semana="",
                    )
                    & ~Q(rol="GUARDIA")
                ),
                name="ck_membresia_jornada_guardia",
            ),
        ]
        indexes = [
            models.Index(fields=["institucion_id", "rol", "estado"], name="ix_membresia_inst_rol_estado"),
        ]

    def clean(self):
        jornada = {
            "puerta_id": self.puerta_id,
            "hora_inicio": self.hora_inicio,
            "hora_fin": self.hora_fin,
            "dias_semana": self.dias_semana,
        }
        if self.rol != self.Rol.GUARDIA:
            sobrantes = [campo for campo, valor in jornada.items() if valor not in (None, "")]
            if sobrantes:
                raise ValidationError({campo: "Solo aplica al rol GUARDIA." for campo in sobrantes})
            return

        faltantes = [campo for campo, valor in jornada.items() if valor in (None, "")]
        if faltantes:
            raise ValidationError({campo: "Es obligatorio para el rol GUARDIA." for campo in faltantes})
        if self.hora_fin <= self.hora_inicio:
            raise ValidationError({"hora_fin": "Debe ser posterior a la hora de inicio."})
        dias = self.dias_semana.split(",")
        if dias != sorted(set(dias)) or not set(dias) <= set("1234567"):
            raise ValidationError({"dias_semana": "Use días del 1 (lunes) al 7 (domingo), sin repetir."})

    def __str__(self):
        return f"Membresía {self.pk} ({self.rol}, {self.estado})"


class AvisoPendiente(models.Model):
    """Aviso de revocación que todavía no llega a RabbitMQ (#41, #84).

    Se guarda en la misma transacción que la baja: si RabbitMQ está caído, la baja no falla y el
    aviso espera aquí hasta que `enviar_avisos` lo publique. Al publicarse se borra.
    `cuerpo` es el evento en JSON, solo con ids: sin nombres, cédula ni correo.
    """

    class Cola(models.TextChoices):
        AUTH = "auth.revocaciones", "ms-auth"
        RETIROS = "retiros.revocaciones", "ms-retiros"

    cola = models.CharField(max_length=30, choices=Cola.choices)
    cuerpo = models.TextField()
    intentos = models.PositiveIntegerField(default=0)
    creado_en = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(cola__in=["auth.revocaciones", "retiros.revocaciones"]), name="ck_aviso_cola"
            ),
        ]

    def __str__(self):
        return f"Aviso {self.pk} ({self.cola})"
