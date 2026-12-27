"""Notificaciones y chat en tiempo real (HU-25 a HU-28).

Portado desde el monolito del primer bimestre (src/apps/chat/models.py), quitando la
dependencia de TenantModel (era específico del monolito): aquí institucion_id es un
campo plano, igual que en los demás microservicios.
"""
from django.db import models
from django.db.models import Q

GLOBAL = 0


class Notificacion(models.Model):
    """Bandeja de notificaciones (con historial). El mensaje NUNCA lleva datos
    personales de menores (FDP_ETC.2)."""

    institucion_id = models.PositiveBigIntegerField(default=GLOBAL, db_index=True)
    emisor_id = models.PositiveBigIntegerField(null=True, blank=True)  # nulo = sistema
    destinatario_id = models.PositiveBigIntegerField()
    tipo = models.CharField(max_length=50)  # RETIRO_REALIZADO, CUIDADOR_SOLICITADO, ACCESO_EMITIDO...
    titulo = models.CharField(max_length=200)
    mensaje = models.CharField(max_length=500)
    referencia = models.CharField(max_length=100, blank=True)
    leida = models.BooleanField(default=False)
    creada_en = models.DateTimeField(auto_now_add=True)
    leida_en = models.DateTimeField(null=True, blank=True)
    # BE-4.7: un reintento/reentrega de RabbitMQ en notificaciones.eventos no debe
    # crear un segundo aviso (ni un segundo push) para el mismo destinatario.
    event_id = models.CharField(max_length=36, null=True, blank=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["destinatario_id", "leida", "creada_en"], name="ix_notif_dest_leida_fecha"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["event_id", "destinatario_id"],
                condition=Q(event_id__isnull=False),
                name="uq_notif_event_destinatario",
            ),
        ]

    def __str__(self):
        return f"[{self.destinatario_id}] {self.tipo}: {self.titulo}"


class SalaChat(models.Model):
    class Tipo(models.TextChoices):
        GENERAL = "GENERAL", "Sala general de la institución"
        PRIVADA = "PRIVADA", "Conversación privada"

    institucion_id = models.PositiveBigIntegerField(default=GLOBAL, db_index=True)
    tipo = models.CharField(max_length=7, choices=Tipo.choices)
    nombre = models.CharField(max_length=100, blank=True)
    creada_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["institucion_id"], condition=Q(tipo="GENERAL"), name="uq_sala_general_por_inst"
            ),
        ]


class SalaParticipante(models.Model):
    institucion_id = models.PositiveBigIntegerField(default=GLOBAL, db_index=True)
    sala = models.ForeignKey(SalaChat, on_delete=models.CASCADE, related_name="participantes")
    usuario_id = models.PositiveBigIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["sala", "usuario_id"], name="uq_sala_participante")]


class MensajeChat(models.Model):
    """Retención de 90 días (una tarea programada borra los más antiguos)."""

    institucion_id = models.PositiveBigIntegerField(default=GLOBAL, db_index=True)
    sala = models.ForeignKey(SalaChat, on_delete=models.CASCADE, related_name="mensajes")
    autor_id = models.PositiveBigIntegerField()
    contenido = models.CharField(max_length=2000)
    enviado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["sala", "enviado_en"], name="ix_mensaje_sala_fecha")]


class LecturaMensajeChat(models.Model):
    """Estado de entrega/lectura de un MensajeChat (documento de arquitectura,
    sección 3.4). Una fila por participante que lo ha leído; si no hay fila para un
    participante, para él sigue "entregado, no leído"."""

    mensaje = models.ForeignKey(MensajeChat, on_delete=models.CASCADE, related_name="lecturas")
    usuario_id = models.PositiveBigIntegerField()
    leido_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["mensaje", "usuario_id"], name="uq_lectura_mensaje_usuario")]


class DispositivoFCM(models.Model):
    """Token de Firebase Cloud Messaging de un dispositivo móvil (HU-25).

    El cliente (app móvil) lo registra tras iniciar sesión y lo reemplaza si Firebase
    le entrega uno nuevo. Un mismo token no puede pertenecer a dos usuarios a la vez
    (FCM los reasigna si se reinstala la app en otro dispositivo/cuenta)."""

    usuario_id = models.PositiveBigIntegerField(db_index=True)
    token = models.CharField(max_length=255, unique=True)
    actualizado_en = models.DateTimeField(auto_now=True)


