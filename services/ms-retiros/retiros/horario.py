"""Reglas de tiempo de los pases. Todo se calcula en la zona del plantel; se compara en UTC."""
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ROTACION = timedelta(seconds=30)


@dataclass(frozen=True)
class Horario:
    """Tiempos del plantel. La salida es la del curso, o la especial del estudiante si la tiene."""

    zona: ZoneInfo
    hora_salida: time
    holgura: timedelta
    apertura_hora: time
    margen: timedelta
    duracion_anticipada: timedelta

    def dia(self, ahora: datetime) -> date:
        """Día local del plantel. En UTC ya puede ser el siguiente."""
        return ahora.astimezone(self.zona).date()

    def apertura(self, dia: date) -> datetime:
        return self._instante(dia, self.apertura_hora)

    def salida(self, dia: date) -> datetime:
        return self._instante(dia, self.hora_salida)

    def vence(self, dia: date) -> datetime:
        return self.salida(dia) + self.holgura

    def inicio_aceptacion(self, dia: date) -> datetime:
        """Primera hora en que la puerta acepta el QR normal o el del temporal."""
        return self.salida(dia) - self.margen

    def _instante(self, dia: date, hora: time) -> datetime:
        # Se pasa a UTC antes de sumar: así la holgura son minutos reales aunque cambie la hora.
        return datetime.combine(dia, hora, tzinfo=self.zona).astimezone(UTC)
