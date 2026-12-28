from datetime import time

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from instituciones.validadores import validar_hora_apertura_qr, validar_ruc_ec, validar_zona_horaria


class Institucion(models.Model):
    """Entidad educativa raíz (multi-tenant) en db_instituciones."""

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        ACTIVA = "ACTIVA", "Activa"
        SUSPENDIDA = "SUSPENDIDA", "Suspendida"
        RECHAZADA = "RECHAZADA", "Rechazada"

    nombre = models.CharField(max_length=200)
    ruc = models.CharField(max_length=13, unique=True, validators=[validar_ruc_ec])
    direccion = models.CharField(max_length=255)
    telefono = models.CharField(max_length=20)
    correo = models.EmailField(max_length=254, unique=True)
    responsable = models.CharField(max_length=150)
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.PENDIENTE)
    motivo_estado = models.CharField(max_length=255, blank=True, default="")
    zona_horaria = models.CharField(
        max_length=64,
        default="America/Guayaquil",
        validators=[validar_zona_horaria],
    )
    retencion_foto_entrega_dias = models.PositiveSmallIntegerField(
        default=90,
        validators=[MinValueValidator(30), MaxValueValidator(365)],
    )
    holgura_minutos = models.PositiveSmallIntegerField(
        default=30,
        validators=[MinValueValidator(15), MaxValueValidator(45)],
    )
    hora_apertura_qr = models.TimeField(
        default=time(6, 0),
        validators=[validar_hora_apertura_qr],
    )
    duracion_anticipada_minutos = models.PositiveSmallIntegerField(
        default=20,
        validators=[MinValueValidator(5), MaxValueValidator(30)],
    )
    margen_previo_minutos = models.PositiveSmallIntegerField(
        default=15,
        validators=[MinValueValidator(0), MaxValueValidator(30)],
    )
    creada_en = models.DateTimeField(auto_now_add=True)
    creada_por_id = models.BigIntegerField(null=True, blank=True)
    resuelta_en = models.DateTimeField(null=True, blank=True)
    resuelta_por_id = models.BigIntegerField(null=True, blank=True)

    class Meta:
        verbose_name = "institución"
        verbose_name_plural = "instituciones"

    def __str__(self) -> str:
        return self.nombre


class Curso(models.Model):
    """Curso de la institución con su hora normal de salida."""

    institucion = models.ForeignKey(
        Institucion,
        on_delete=models.CASCADE,
        related_name="cursos",
        db_column="institucion_id",
    )
    nombre = models.CharField(max_length=80)
    hora_salida = models.TimeField()
    activo = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["institucion", "nombre"], name="uq_curso_inst_nombre"),
        ]

    def __str__(self) -> str:
        return f"{self.nombre} ({self.institucion_id})"


class Puerta(models.Model):
    """Puerta física de acceso y retiro por institución."""

    institucion = models.ForeignKey(
        Institucion,
        on_delete=models.CASCADE,
        related_name="puertas",
        db_column="institucion_id",
    )
    nombre = models.CharField(max_length=80)
    activa = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["institucion", "nombre"], name="uq_puerta_inst_nombre"),
        ]

    def __str__(self) -> str:
        return f"{self.nombre} ({self.institucion_id})"
