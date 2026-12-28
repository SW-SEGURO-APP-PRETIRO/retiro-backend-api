"""Doble de `ms-identidades` con memoria. Sigue el contrato de las rutas internas de la PR #106."""
from cuentas.errores import Conflicto, ServicioNoDisponible
from cuentas.identidades import ADMIN_ESCOLAR, Contexto, Membresia


class PlantelFalso:
    def __init__(self):
        self.filas: list[Membresia] = []
        self.cedulas: dict[int, str] = {}
        # Llamadas que cambian algo, en orden.
        self.hechas: list[str] = []
        self.sustituciones: list[dict] = []
        # Nombre de la llamada -> "antes" (no llega) o "despues" (se hace y se pierde la respuesta).
        self.cortes: dict[str, str] = {}
        # Algo que ocurre en otro servicio justo antes de esa llamada.
        self.justo_antes: dict[str, object] = {}

    def poner(self, usuario_id, rol=ADMIN_ESCOLAR, institucion_id=7, activa=True, cedula=None):
        self.filas = [f for f in self.filas if (f.usuario_id, f.rol, f.institucion_id) != (usuario_id, rol, institucion_id)]
        self.filas.append(Membresia(usuario_id, rol, institucion_id, activa))
        self.cedulas.setdefault(usuario_id, cedula or f"cedula-{usuario_id}")

    def administradores(self, institucion_id=7) -> list[int]:
        return [
            f.usuario_id for f in self.filas if f.activa and (f.rol, f.institucion_id) == (ADMIN_ESCOLAR, institucion_id)
        ]

    def _llamada(self, nombre, cambio):
        self.justo_antes.pop(nombre, lambda: None)()
        corte = self.cortes.pop(nombre, None)
        if corte == "antes":
            raise ServicioNoDisponible
        resultado = cambio()
        self.hechas.append(nombre)
        if corte == "despues":
            raise ServicioNoDisponible
        return resultado

    def contexto(self, usuario_id, *, es_admin_sistema):
        return Contexto(1, "ADMIN_SISTEMA", None) if es_admin_sistema else Contexto(45, "PADRE", 7)

    def membresias(self, *, rol=None, institucion_id=None, usuario_ids=None, solo_activas=True):
        if self.cortes.pop("membresias", None):
            raise ServicioNoDisponible
        return [
            f for f in self.filas
            if rol in (None, f.rol) and institucion_id in (None, f.institucion_id)
            and (usuario_ids is None or f.usuario_id in usuario_ids) and (f.activa or not solo_activas)
        ]

    def crear_perfil(self, *, usuario_id, institucion_id, rol, persona):
        def cambio():
            duena = next((u for u, cedula in self.cedulas.items() if cedula == persona["cedula"]), usuario_id)
            suyas = [f for f in self.filas if f.usuario_id == usuario_id]
            igual = Membresia(usuario_id, rol, institucion_id, True)
            if duena != usuario_id or self.cedulas.get(usuario_id, persona["cedula"]) != persona["cedula"]:
                raise Conflicto
            if suyas and igual not in suyas:
                raise Conflicto
            if not suyas:
                self.poner(usuario_id, rol, institucion_id, cedula=persona["cedula"])

        self._llamada("crear_perfil", cambio)

    def sustituir_administrador(self, **datos):
        def cambio():
            anterior, nuevo, plantel = datos["anterior_usuario_id"], datos["nuevo_usuario_id"], datos["institucion_id"]
            suyas = [f for f in self.filas if f.usuario_id == nuevo]
            otro_rol = any(f.activa and (f.rol, f.institucion_id) != (ADMIN_ESCOLAR, plantel) for f in suyas)
            if anterior == nuevo or anterior not in self.administradores(plantel) or not suyas or otro_rol:
                raise Conflicto
            self.poner(nuevo, institucion_id=plantel)
            self.poner(anterior, institucion_id=plantel, activa=False)
            self.sustituciones.append(datos)

        self._llamada("sustituir", cambio)
