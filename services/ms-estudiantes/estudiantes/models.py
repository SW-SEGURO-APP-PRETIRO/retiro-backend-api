from django.db import models

from estudiantes.validadores import validar_cedula_ec, validar_fecha_nacimiento


class Estudiante(models.Model):
    """Padrón estudiantil de la institución (db_estudiantes). Sin FKs a otras bases."""

    class Estado(models.TextChoices):
        ACTIVO = "ACTIVO", "Activo"
        INACTIVO = "INACTIVO", "Inactivo"

    institucion_id = models.BigIntegerField(db_index=True)
    cedula = models.CharField(max_length=10, validators=[validar_cedula_ec])
    nombres = models.CharField(max_length=100)
    apellidos = models.CharField(max_length=100)
    fecha_nacimiento = models.DateField(validators=[validar_fecha_nacimiento])
    curso_id = models.BigIntegerField()
    hora_salida_especial = models.TimeField(null=True, blank=True)
    foto_key = models.CharField(max_length=255, null=True, blank=True)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.ACTIVO)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["institucion_id", "cedula"], name="uq_estudiante_inst_cedula"),
        ]
        indexes = [
            models.Index(fields=["institucion_id", "apellidos"], name="ix_estudiante_inst_apellidos"),
        ]

    def __str__(self) -> str:
        return f"{self.apellidos} {self.nombres}"


class RelacionPadreEstudiante(models.Model):
    """Vínculo legal padre-estudiante administrado por el Administrador Escolar."""

    institucion_id = models.BigIntegerField(db_index=True)
    padre_perfil_id = models.BigIntegerField(db_index=True)
    estudiante = models.ForeignKey(
        Estudiante,
        on_delete=models.PROTECT,
        related_name="relaciones",
        db_column="estudiante_id",
    )
    vigente = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["padre_perfil_id", "estudiante"],
                name="uq_relacion_padre_estudiante",
            ),
        ]

    def __str__(self) -> str:
        return f"Padre {self.padre_perfil_id} -> Estudiante {self.estudiante_id}"
