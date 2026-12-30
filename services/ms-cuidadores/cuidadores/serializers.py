from rest_framework import serializers

from cuidadores.autorizaciones import esta_vigente
from cuidadores.bloqueos import esta_bloqueada
from cuidadores.conflictos import correo_registrado
from cuidadores.models import AutorizacionCuidador, Cuidador, PersonaBloqueada, PropuestaFijo
from cuidadores.services import descifrar_correo


class DetalleErrorSerializer(serializers.Serializer):
    detalle = serializers.CharField()


class HealthSerializer(serializers.Serializer):
    estado = serializers.CharField()
    servicio = serializers.CharField()


class FiltrosSerializer(serializers.Serializer):
    estado = serializers.ChoiceField(choices=AutorizacionCuidador.Estado.choices, required=False)
    tipo = serializers.ChoiceField(choices=Cuidador.Tipo.choices, required=False, source="cuidador__tipo")
    estudiante_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False)


class _DatosCuidadorSerializer(serializers.Serializer):
    estudiante_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    cedula = serializers.CharField(max_length=10)
    nombres = serializers.CharField(max_length=100)
    apellidos = serializers.CharField(max_length=100)
    foto_documento = serializers.FileField(help_text="Foto del documento: solo PNG, hasta 5 MB.")


class SolicitudFijoSerializer(_DatosCuidadorSerializer):
    correo = serializers.EmailField(
        max_length=254, help_text="Se guarda cifrado hasta crear la cuenta del fijo, que recibe ahí su clave."
    )


class TemporalSerializer(_DatosCuidadorSerializer):
    fecha_inicio = serializers.DateField()
    fecha_fin = serializers.DateField(help_text="De 1 a 7 días, contando el primero.")


class TitularSerializer(serializers.Serializer):
    institucion_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    estudiante_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    perfil_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)


class RechazoSerializer(serializers.Serializer):
    motivo_rechazo = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class CuidadorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Cuidador
        fields = ["id", "tipo", "es_titular", "nombres", "apellidos"]
        read_only_fields = fields


class CuidadorDetalleSerializer(CuidadorSerializer):
    class Meta(CuidadorSerializer.Meta):
        fields = [*CuidadorSerializer.Meta.fields, "cedula"]
        read_only_fields = fields


class AutorizacionSerializer(serializers.ModelSerializer):
    cuidador = CuidadorSerializer(read_only=True)
    vigente = serializers.SerializerMethodField(
        help_text="Aprobada, sin vencer y con la firma correcta. Un temporal vencido sigue en APROBADA."
    )
    bloqueada = serializers.SerializerMethodField(
        help_text="La persona tiene un impedimento activo para este estudiante: no puede retirar."
    )

    class Meta:
        model = AutorizacionCuidador
        fields = [
            "id", "estudiante_id", "cuidador", "estado", "vigente", "fecha_inicio", "fecha_fin",
            "solicitada_por_perfil_id", "solicitada_en", "acceso_emitido_en", "rechazada_en", "motivo_rechazo",
            "revocada_en", "bloqueada",
        ]
        read_only_fields = fields

    def get_vigente(self, autorizacion) -> bool:
        return esta_vigente(autorizacion)

    def get_bloqueada(self, autorizacion) -> bool:
        # El listado lo trae anotado; tras aprobar, rechazar o revocar se consulta.
        if hasattr(autorizacion, "bloqueada"):
            return autorizacion.bloqueada
        return esta_bloqueada(autorizacion.institucion_id, autorizacion.estudiante_id, autorizacion.cuidador.cedula)

    def to_representation(self, autorizacion):
        datos = super().to_representation(autorizacion)
        # El padre ve el nombre que él escribió. El de `Cuidador` puede venir de otro padre y le
        # revelaría que la cédula ya estaba registrada.
        cuidador = autorizacion.cuidador
        if self._rol() == "PADRE" and cuidador.tipo == Cuidador.Tipo.FIJO and not cuidador.es_titular:
            datos["cuidador"].update(self._nombre_propuesto(autorizacion))
        return datos

    def _rol(self) -> str | None:
        return getattr(self.context.get("actor"), "rol", None)

    def _nombre_propuesto(self, autorizacion) -> dict:
        # El listado y el detalle lo traen anotado; tras solicitar o revocar se consulta.
        if hasattr(autorizacion, "nombres_propuestos"):
            return {"nombres": autorizacion.nombres_propuestos, "apellidos": autorizacion.apellidos_propuestos}
        propuesta = (
            autorizacion.cuidador.propuestas.filter(solicitada_por_perfil_id=autorizacion.solicitada_por_perfil_id)
            .order_by("-pk")
            .first()
        )
        return {"nombres": propuesta and propuesta.nombres, "apellidos": propuesta and propuesta.apellidos}


class AutorizacionDetalleSerializer(AutorizacionSerializer):
    # La cédula solo va en el detalle, no en el listado.
    cuidador = CuidadorDetalleSerializer(read_only=True)
    correo_registrado = serializers.SerializerMethodField(
        help_text="Solo para `ADMIN_ESCOLAR`, en una solicitud pendiente de un fijo sin cuenta: recibirá ahí su "
        "clave. Debe confirmarlo con la persona antes de aprobar. En otro caso, null."
    )
    datos_en_conflicto = serializers.SerializerMethodField(
        help_text="Solo para `ADMIN_ESCOLAR`: otro padre registró a este fijo con otro nombre o correo. "
        "En los demás roles, null."
    )

    class Meta(AutorizacionSerializer.Meta):
        fields = [*AutorizacionSerializer.Meta.fields, "correo_registrado", "datos_en_conflicto"]
        read_only_fields = fields

    def get_correo_registrado(self, autorizacion) -> str | None:
        if self._rol() != "ADMIN_ESCOLAR" or autorizacion.estado != AutorizacionCuidador.Estado.PENDIENTE:
            return None
        return correo_registrado(autorizacion.cuidador_id)

    def get_datos_en_conflicto(self, autorizacion) -> bool | None:
        if self._rol() != "ADMIN_ESCOLAR":
            return None
        return autorizacion.cuidador.propuestas.filter(estado=PropuestaFijo.Estado.CONFLICTO).exists()


class ConflictoSerializer(serializers.ModelSerializer):
    """`cuidador` lleva los datos válidos hoy; `nombres` y `apellidos`, los que propuso este padre."""

    cuidador = CuidadorDetalleSerializer(read_only=True)
    tiene_cuenta = serializers.SerializerMethodField(
        help_text="Si es verdadero no se puede aceptar: antes hay que bloquear y corregir la cuenta."
    )

    class Meta:
        model = PropuestaFijo
        fields = ["id", "cuidador", "nombres", "apellidos", "solicitada_por_perfil_id", "registrada_en", "tiene_cuenta"]
        read_only_fields = fields

    def get_tiene_cuenta(self, propuesta) -> bool:
        return propuesta.cuidador.perfil_id is not None


class ConflictoDetalleSerializer(ConflictoSerializer):
    # Los correos solo van en el detalle.
    correo_registrado = serializers.SerializerMethodField(help_text="El válido hoy. Null si la cuenta ya existe.")
    correo_propuesto = serializers.SerializerMethodField(help_text="El que envió este padre.")

    class Meta(ConflictoSerializer.Meta):
        fields = [*ConflictoSerializer.Meta.fields, "correo_registrado", "correo_propuesto"]
        read_only_fields = fields

    def get_correo_registrado(self, propuesta) -> str | None:
        return correo_registrado(propuesta.cuidador_id)

    def get_correo_propuesto(self, propuesta) -> str | None:
        return descifrar_correo(propuesta)


class ResolverConflictoSerializer(serializers.Serializer):
    aceptar = serializers.BooleanField(
        help_text="Verdadero: los datos propuestos son los correctos. Falso: se conservan los registrados."
    )


class ConflictoResueltoSerializer(serializers.ModelSerializer):
    class Meta:
        model = PropuestaFijo
        fields = ["id", "estado", "resuelta_en"]
        read_only_fields = fields


class BloqueoSerializer(serializers.ModelSerializer):
    class Meta:
        model = PersonaBloqueada
        fields = ["id", "estudiante_id", "cedula", "motivo", "activa", "registrada_por_id", "registrada_en"]
        read_only_fields = ["id", "activa", "registrada_por_id", "registrada_en"]
        extra_kwargs = {"estudiante_id": {"min_value": 1, "max_value": 2**63 - 1}}


class FiltrosBloqueoSerializer(serializers.Serializer):
    estudiante_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False)
    cedula = serializers.CharField(max_length=10, required=False)
    activa = serializers.BooleanField(required=False, allow_null=True, default=None)


class VerificacionSerializer(serializers.Serializer):
    autorizacion_id = serializers.IntegerField()
    institucion_id = serializers.IntegerField()
    estudiante_id = serializers.IntegerField()
    cuidador_id = serializers.IntegerField()
    tipo = serializers.ChoiceField(choices=Cuidador.Tipo.choices)
    es_titular = serializers.BooleanField()
    perfil_id = serializers.IntegerField(allow_null=True)
    estado = serializers.ChoiceField(choices=AutorizacionCuidador.Estado.choices)
    fecha_inicio = serializers.DateField(allow_null=True)
    fecha_fin = serializers.DateField(allow_null=True)
    puede_retirar = serializers.BooleanField(help_text="Solo es verdadero si motivo es VIGENTE.")
    motivo = serializers.ChoiceField(choices=["VIGENTE", "NO_VIGENTE", "FIRMA_INVALIDA", "PERSONA_BLOQUEADA"])
    solicitada_por_perfil_id = serializers.IntegerField(
        help_text="Perfil del padre que pidió la autorización."
    )


class ConsultaVerificacionSerializer(serializers.Serializer):
    institucion_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)


class FotoDocumentoSerializer(serializers.Serializer):
    contenido = serializers.CharField()
    tipo = serializers.CharField()


class FichaPuertaSerializer(serializers.Serializer):
    """Sin teléfono ni correo. La foto va solo si no es el titular."""

    autorizacion_id = serializers.IntegerField()
    institucion_id = serializers.IntegerField()
    estudiante_id = serializers.IntegerField()
    cuidador_id = serializers.IntegerField()
    es_titular = serializers.BooleanField()
    nombres = serializers.CharField()
    apellidos = serializers.CharField()
    numero_documento = serializers.CharField()
    foto_documento = FotoDocumentoSerializer(allow_null=True)
