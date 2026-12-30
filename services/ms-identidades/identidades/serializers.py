from rest_framework import serializers

from identidades.models import MembresiaInstitucion, PerfilPersona
from shared.validadores import validar_cedula_ec

ID_MAXIMO = 2**63 - 1


class DetalleErrorSerializer(serializers.Serializer):
    detalle = serializers.CharField()


class HealthSerializer(serializers.Serializer):
    estado = serializers.CharField()
    servicio = serializers.CharField()


class DiasSemanaField(serializers.ListField):
    """En la API es una lista de enteros; en la tabla, texto separado por comas."""

    child = serializers.IntegerField(min_value=1, max_value=7)

    def to_representation(self, value):
        return [int(dia) for dia in value.split(",")] if value else []


class AltaMembresiaSerializer(serializers.Serializer):
    usuario_id = serializers.IntegerField(min_value=1, max_value=ID_MAXIMO)
    rol = serializers.ChoiceField(choices=MembresiaInstitucion.Rol.choices)
    puerta_id = serializers.IntegerField(
        min_value=1, max_value=ID_MAXIMO, required=False, allow_null=True, help_text="Obligatorio para GUARDIA."
    )
    hora_inicio = serializers.TimeField(required=False, allow_null=True, help_text="Obligatorio para GUARDIA.")
    hora_fin = serializers.TimeField(
        required=False, allow_null=True, help_text="Obligatorio para GUARDIA. Posterior a hora_inicio."
    )
    dias_semana = DiasSemanaField(
        required=False, max_length=7, help_text="Obligatorio para GUARDIA. 1 es lunes y 7 es domingo, sin repetir."
    )


class JornadaSerializer(serializers.ModelSerializer):
    dias_semana = DiasSemanaField(read_only=True)

    class Meta:
        model = MembresiaInstitucion
        fields = [
            "id", "institucion_id", "rol", "puerta_id", "hora_inicio", "hora_fin", "dias_semana", "estado",
            "asignada_en",
        ]
        read_only_fields = fields


class MembresiaSerializer(JornadaSerializer):
    # `perfil` lo asigna services.con_perfiles() antes de serializar.
    nombres = serializers.CharField(source="perfil.nombres", read_only=True, default="")
    apellidos = serializers.CharField(source="perfil.apellidos", read_only=True, default="")
    perfil_id = serializers.IntegerField(
        source="perfil.pk",
        read_only=True,
        default=None,
        allow_null=True,
        help_text="Es el `padre_perfil_id` que pide ms-estudiantes al vincular. Null si la cuenta no tiene perfil.",
    )

    class Meta(JornadaSerializer.Meta):
        fields = ["usuario_id", "perfil_id", "nombres", "apellidos", *JornadaSerializer.Meta.fields]
        read_only_fields = fields


class MembresiaEnPlantelSerializer(serializers.ModelSerializer):
    class Meta:
        model = MembresiaInstitucion
        fields = ["id", "institucion_id", "rol", "estado"]
        read_only_fields = fields


class PerfilEnPlantelSerializer(serializers.ModelSerializer):
    # Sin cédula, teléfono ni foto: quien vincula a un padre solo necesita confirmar quién es.
    membresia = MembresiaEnPlantelSerializer(read_only=True, help_text="La del plantel del token.")

    class Meta:
        model = PerfilPersona
        fields = ["id", "usuario_id", "nombres", "apellidos", "membresia"]
        read_only_fields = fields


class PadreEnPlantelConsultaSerializer(serializers.Serializer):
    institucion_id = serializers.IntegerField(min_value=1, max_value=ID_MAXIMO)


class PadreInternoSerializer(serializers.ModelSerializer):
    # Con cédula: `ms-cuidadores` la necesita para el pase del titular y para comprobar bloqueos.
    perfil_id = serializers.IntegerField(source="pk", read_only=True)

    class Meta:
        model = PerfilPersona
        fields = ["perfil_id", "usuario_id", "cedula", "nombres", "apellidos"]
        read_only_fields = fields


class FotoPadreSerializer(serializers.Serializer):
    """Solo la imagen. La ruta del pase titular no usa este cuerpo."""

    contenido = serializers.CharField()
    tipo = serializers.ChoiceField(choices=["image/png", "image/jpeg"])


class MiPerfilSerializer(serializers.ModelSerializer):
    # Sin `foto_documento_key`: es la ubicación del objeto cifrado.
    membresia = JornadaSerializer(
        read_only=True, allow_null=True, help_text="La del rol y plantel del token. Null para ADMIN_SISTEMA."
    )

    class Meta:
        model = PerfilPersona
        fields = ["id", "usuario_id", "cedula", "nombres", "apellidos", "telefono", "actualizado_en", "membresia"]
        read_only_fields = fields


class RolDePlantelSerializer(serializers.Serializer):
    rol = serializers.ChoiceField(choices=MembresiaInstitucion.Rol.choices)
    institucion_id = serializers.IntegerField()


class MembresiaInternaSerializer(serializers.ModelSerializer):
    """Sin nombres ni cédula: `ms-auth` solo cruza ids con sus cuentas."""

    class Meta:
        model = MembresiaInstitucion
        fields = ["usuario_id", "rol", "institucion_id", "estado"]


class BuscarMembresiasSerializer(serializers.Serializer):
    rol = serializers.ChoiceField(choices=MembresiaInstitucion.Rol.choices, required=False)
    estado = serializers.ChoiceField(choices=MembresiaInstitucion.Estado.choices, required=False)
    institucion_id = serializers.IntegerField(min_value=1, max_value=ID_MAXIMO, required=False)
    usuario_id = serializers.CharField(
        required=False, help_text="Lista separada por comas, hasta 100 ids. Ejemplo: `3,8,15`."
    )

    MAXIMO_IDS = 100

    def validate(self, datos):
        # DRF trata `usuario_id=` como ausente, y sin filtro saldrían todas las membresías.
        if "usuario_id" in self.initial_data and "usuario_id" not in datos:
            raise serializers.ValidationError({"usuario_id": ["Use ids positivos separados por comas."]})
        return datos

    def validate_usuario_id(self, valor: str) -> list[int]:
        partes = [parte.strip() for parte in valor.split(",")]
        # isascii: isdigit() también acepta dígitos como "²".
        # El largo va antes de int(): con miles de dígitos, int() lanza ValueError (500).
        largo = len(str(ID_MAXIMO))
        if not all(p.isascii() and p.isdigit() and len(p) <= largo and 0 < int(p) <= ID_MAXIMO for p in partes):
            raise serializers.ValidationError("Use ids positivos separados por comas.")
        if len(partes) > self.MAXIMO_IDS:
            raise serializers.ValidationError(f"Hasta {self.MAXIMO_IDS} ids por consulta.")
        return sorted({int(p) for p in partes})


class SustituirAdministradorSerializer(serializers.Serializer):
    institucion_id = serializers.IntegerField(min_value=1, max_value=ID_MAXIMO)
    anterior_usuario_id = serializers.IntegerField(min_value=1, max_value=ID_MAXIMO)
    nuevo_usuario_id = serializers.IntegerField(min_value=1, max_value=ID_MAXIMO)
    actor_id = serializers.IntegerField(
        min_value=1, max_value=ID_MAXIMO, help_text="El `ADMIN_SISTEMA` que la pide, para la auditoría."
    )
    ip_origen = serializers.IPAddressField(required=False, allow_null=True, default=None)


class SustitucionSerializer(serializers.Serializer):
    nueva = MembresiaInternaSerializer()
    anterior = MembresiaInternaSerializer()


class ContextoSerializer(serializers.Serializer):
    perfil_id = serializers.IntegerField()
    membresias = RolDePlantelSerializer(many=True)


class PerfilCreadoSerializer(serializers.Serializer):
    perfil_id = serializers.IntegerField()


class CrearPerfilSerializer(serializers.Serializer):
    """Solo administradores: los demás roles exigen foto, puerta o jornada, y los da de alta el plantel."""

    ROLES = ["ADMIN_ESCOLAR", "ADMIN_SISTEMA"]

    usuario_id = serializers.IntegerField(min_value=1, max_value=ID_MAXIMO)
    institucion_id = serializers.IntegerField(
        min_value=1, max_value=ID_MAXIMO, allow_null=True, help_text="Null solo para ADMIN_SISTEMA."
    )
    rol = serializers.ChoiceField(choices=ROLES)
    cedula = serializers.CharField(max_length=10, validators=[validar_cedula_ec])
    nombres = serializers.CharField(max_length=100)
    apellidos = serializers.CharField(max_length=100)
    telefono = serializers.CharField(max_length=15, allow_blank=True, required=False, default="")

    def validate(self, datos):
        if (datos["rol"] == "ADMIN_SISTEMA") != (datos["institucion_id"] is None):
            raise serializers.ValidationError(
                {"institucion_id": "Es obligatorio para ADMIN_ESCOLAR y va null para ADMIN_SISTEMA."}
            )
        return datos
