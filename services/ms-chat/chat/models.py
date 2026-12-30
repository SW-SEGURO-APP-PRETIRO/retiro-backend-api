"""Las cuatro tablas de `db_chat`. Los usuarios y el plantel son ids de otros servicios."""
from django.db import models
from django.db.models import Q


class SalaChat(models.Model):
    class Tipo(models.TextChoices):
        GENERAL = "GENERAL", "Sala general del plantel"
        PRIVADA = "PRIVADA", "Conversación privada"

    institucion_id = models.PositiveBigIntegerField()
    tipo = models.CharField(max_length=7, choices=Tipo.choices)
    nombre = models.CharField(max_length=100, blank=True)
    # "menor-mayor" con los ids de las dos cuentas. Vacía en la general.
    pareja = models.CharField(max_length=41, blank=True, default="")
    creada_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # Una general por plantel y una privada por pareja, aunque lleguen dos peticiones a la vez.
            models.UniqueConstraint(fields=["institucion_id", "tipo", "pareja"], name="uq_sala_plantel_tipo_pareja"),
            models.CheckConstraint(
                condition=(Q(tipo="GENERAL") & Q(pareja="")) | (Q(tipo="PRIVADA") & ~Q(pareja="")),
                name="ck_sala_pareja_segun_tipo",
            ),
        ]


class SalaParticipante(models.Model):
    institucion_id = models.PositiveBigIntegerField()
    sala = models.ForeignKey(SalaChat, on_delete=models.CASCADE, related_name="participantes")
    usuario_id = models.PositiveBigIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["sala", "usuario_id"], name="uq_sala_participante")]
        indexes = [models.Index(fields=["institucion_id", "usuario_id"], name="ix_participante_plantel_cuenta")]


class MensajeChat(models.Model):
    """Se borra a los 90 días (`purgar_mensajes`)."""

    institucion_id = models.PositiveBigIntegerField()
    sala = models.ForeignKey(SalaChat, on_delete=models.CASCADE, related_name="mensajes")
    autor_id = models.PositiveBigIntegerField()
    contenido = models.CharField(max_length=2000)
    enviado_en = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=["sala", "id"], name="ix_mensaje_sala_id")]


class LecturaMensajeChat(models.Model):
    """Una fila por cada persona que leyó el mensaje. El autor no tiene."""

    mensaje = models.ForeignKey(MensajeChat, on_delete=models.CASCADE, related_name="lecturas")
    usuario_id = models.PositiveBigIntegerField()
    leido_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["mensaje", "usuario_id"], name="uq_lectura_mensaje_usuario")]
