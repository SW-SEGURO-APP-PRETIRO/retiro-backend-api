"""Tablas de db_retiros (docs/database-model.md).

`institucion_id`, `cuidador_id`, `estudiante_id`, `autorizacion_id`, `puerta_id` y
`guardia_perfil_id` son referencias a otros servicios: no hay claves foráneas entre bases.
"""
from django.db import models
from django.db.models import Q
from django.utils import timezone


class SesionSalida(models.Model):
    """Sesión del QR dinámico de un padre o de un fijo. No es la jornada del guardia."""

    class Estado(models.TextChoices):
        VIGENTE = "VIGENTE", "Vigente"
        EXPIRADA = "EXPIRADA", "Expirada"
        ANULADA = "ANULADA", "Anulada"

    class Modalidad(models.TextChoices):
        NORMAL = "NORMAL", "Normal"
        ANTICIPADA = "ANTICIPADA", "Anticipada"

    institucion_id = models.PositiveBigIntegerField()
    cuidador_id = models.PositiveBigIntegerField()
    inicia_en = models.DateTimeField(default=timezone.now)
    expira_en = models.DateTimeField()
    rotacion_actual = models.PositiveIntegerField(default=1)
    estado = models.CharField(max_length=8, choices=Estado.choices, default=Estado.VIGENTE)
    # Entra en la firma de cada pase: cambiarla en la base invalida el código.
    modalidad = models.CharField(max_length=10, choices=Modalidad.choices, default=Modalidad.NORMAL)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(estado__in=["VIGENTE", "EXPIRADA", "ANULADA"]), name="ck_sesion_estado"
            ),
            models.CheckConstraint(
                condition=Q(modalidad__in=["NORMAL", "ANTICIPADA"]), name="ck_sesion_modalidad"
            ),
        ]
        indexes = [models.Index(fields=["institucion_id", "cuidador_id", "estado"], name="ix_sesion_inst_cuid_estado")]

    def __str__(self):
        return f"Sesión {self.pk} ({self.estado})"


class PaseQR(models.Model):
    """Un código QR. Aquí solo vive el hash del token; nunca el token ni nombres.

    El dinámico tiene una fila por rotación. El estático tiene una sola para todo el rango.
    """

    class Tipo(models.TextChoices):
        ESTATICO = "ESTATICO", "Estático (cuidador temporal)"
        DINAMICO = "DINAMICO", "Dinámico (sesión de salida)"

    class Estado(models.TextChoices):
        VIGENTE = "VIGENTE", "Vigente"
        USADO = "USADO", "Usado"
        EXPIRADO = "EXPIRADO", "Expirado"
        ANULADO = "ANULADO", "Anulado"

    institucion_id = models.PositiveBigIntegerField()
    cuidador_id = models.PositiveBigIntegerField()
    tipo = models.CharField(max_length=8, choices=Tipo.choices)
    sesion = models.ForeignKey(SesionSalida, null=True, blank=True, on_delete=models.PROTECT, related_name="pases")
    hash_token = models.CharField(max_length=64, unique=True)
    numero_rotacion = models.PositiveIntegerField(default=0)
    # Cuenta que lo pidió (`sub` del JWT) y cuándo se emitió su access: con esto un bloqueo llega a sus
    # pases (BE-3.3). En el estático es el padre. Nulos solo en filas anteriores, cuya firma ya no vale.
    emisor_id = models.PositiveBigIntegerField(null=True)
    acceso_emitido_en = models.DateTimeField(null=True)
    creado_en = models.DateTimeField(default=timezone.now)
    expira_en = models.DateTimeField()
    usado_en = models.DateTimeField(null=True, blank=True)
    # Solo ESTATICO: último día, en la zona del plantel, en que se consumió. Lo escribe BE-3.2.
    ultimo_dia_consumido = models.DateField(null=True, blank=True)
    estado = models.CharField(max_length=8, choices=Estado.choices, default=Estado.VIGENTE)
    firma_hmac = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(tipo="ESTATICO", sesion__isnull=True) | Q(tipo="DINAMICO", sesion__isnull=False),
                name="ck_pase_tipo_sesion",
            ),
            # El estático se consume por día: nunca queda USADO para siempre.
            models.CheckConstraint(
                condition=Q(estado__in=["VIGENTE", "EXPIRADO", "ANULADO"])
                | Q(estado="USADO", tipo="DINAMICO", usado_en__isnull=False),
                name="ck_pase_estado",
            ),
            models.CheckConstraint(
                condition=Q(ultimo_dia_consumido__isnull=True) | Q(tipo="ESTATICO"), name="ck_pase_dia_consumido"
            ),
            models.UniqueConstraint(
                fields=["sesion", "numero_rotacion"], condition=Q(sesion__isnull=False), name="uq_pase_sesion_rotacion"
            ),
            # ms-cuidadores crea un Cuidador por cada temporal: esto deja un solo código vivo.
            models.UniqueConstraint(
                fields=["institucion_id", "cuidador_id"],
                condition=Q(tipo="ESTATICO", estado="VIGENTE"),
                name="uq_pase_estatico_vigente",
            ),
        ]
        indexes = [models.Index(fields=["emisor_id", "estado"], name="ix_pase_emisor_estado")]

    def __str__(self):
        # Sin hash: este texto puede terminar en un log.
        return f"Pase {self.pk} ({self.tipo}, {self.estado})"


class PaseEstudiante(models.Model):
    """Estudiante incluido en un pase, con su propia autorización."""

    institucion_id = models.PositiveBigIntegerField()
    pase = models.ForeignKey(PaseQR, on_delete=models.PROTECT, related_name="estudiantes")
    estudiante_id = models.PositiveBigIntegerField()
    autorizacion_id = models.PositiveBigIntegerField()
    retirado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["pase", "estudiante_id"], name="uq_pase_estudiante")]
        # Lo usa BE-3.3 para invalidar los pases de una autorización revocada.
        indexes = [models.Index(fields=["institucion_id", "autorizacion_id"], name="ix_pase_est_inst_autoriz")]

    def __str__(self):
        return f"Pase {self.pase_id}, estudiante {self.estudiante_id}"


class Retiro(models.Model):
    """Entrega de un estudiante. La escribe la confirmación del guardia (BE-3.5)."""

    institucion_id = models.PositiveBigIntegerField()
    pase = models.ForeignKey(PaseQR, on_delete=models.PROTECT, related_name="retiros")
    guardia_perfil_id = models.PositiveBigIntegerField()
    puerta_id = models.PositiveBigIntegerField()
    estudiante_id = models.PositiveBigIntegerField()
    # Clave del objeto cifrado, no la imagen.
    foto_entrega_key = models.CharField(max_length=255, blank=True)
    fecha_hora = models.DateTimeField(default=timezone.now)
    # Día en la zona del plantel. Quien registra lo calcula: este servicio no guarda esa zona.
    fecha_local = models.DateField()

    class Meta:
        constraints = [
            # El QR estático es la misma fila cada día: la entrega se distingue por fecha_local.
            models.UniqueConstraint(
                fields=["pase", "estudiante_id", "fecha_local"], name="uq_retiro_pase_estudiante_dia"
            ),
            models.UniqueConstraint(
                fields=["institucion_id", "estudiante_id", "fecha_local"], name="uq_retiro_estudiante_dia"
            ),
        ]

    def __str__(self):
        return f"Retiro {self.pk}"


class AvisoPendiente(models.Model):
    """`pase.emitido` o `retiro.confirmado` que todavía no llega a RabbitMQ (#36).

    Se guarda en la misma transacción que el pase o la entrega. Si RabbitMQ está caído, el hecho
    no se deshace y el aviso espera aquí hasta que `enviar_avisos` lo publique. Al publicarse se
    borra. `cuerpo` es el evento en JSON: identificadores, la frase genérica de la bandeja y, en
    la copia de auditoría, categoría, resultado e IP. No entra en las 25 tablas: es la cola de
    salida, como `EvidenciaHuerfana`. `clave` impide guardar dos veces el mismo hecho en la misma
    cola. `reclamado_en` lo aparta mientras un proceso lo envía.
    """

    class Cola(models.TextChoices):
        AUDITORIA = "audit.events", "Auditoría"
        NOTIFICACIONES = "notificaciones.eventos", "Notificaciones"

    cola = models.CharField(max_length=30, choices=Cola.choices)
    clave = models.CharField(max_length=80)
    cuerpo = models.TextField()
    intentos = models.PositiveIntegerField(default=0)
    # Tomado por un envío. Otro proceso no publica la misma fila hasta que venza.
    reclamado_en = models.DateTimeField(null=True)
    # El cuerpo no se puede publicar. Un fallo de red no lo marca: ese se reintenta.
    detenido = models.BooleanField(default=False)
    creado_en = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(cola__in=["audit.events", "notificaciones.eventos"]), name="ck_aviso_cola"
            ),
            models.UniqueConstraint(fields=["cola", "clave"], name="uq_aviso_cola_clave"),
        ]

    def __str__(self):
        return f"Aviso {self.pk} ({self.cola})"


class EvidenciaHuerfana(models.Model):
    """Objeto subido que no quedó en un `Retiro`. La purga lo borra en la siguiente vuelta."""

    institucion_id = models.PositiveBigIntegerField()
    clave = models.CharField(max_length=255, unique=True)
    creada_en = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"Evidencia huérfana {self.pk}"
