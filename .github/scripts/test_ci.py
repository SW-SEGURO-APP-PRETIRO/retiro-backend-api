import pytest

from ci import OBLIGATORIOS, detectar, problemas, servicios_existentes

TODOS = ["ms-auditoria", "ms-cuidadores", "ms-identidades"]


@pytest.mark.parametrize(
    ("cambiados", "probar", "construir"),
    [
        (["services/ms-cuidadores/cuidadores/models.py"], ["ms-cuidadores"], []),
        (["services/ms-cuidadores/Dockerfile"], ["ms-cuidadores"], ["ms-cuidadores"]),
        (["services/ms-cuidadores/requirements.txt"], ["ms-cuidadores"], ["ms-cuidadores"]),
        (["contracts/openapi-ms-identidades.yaml"], ["ms-identidades"], []),
        (["shared/jwt_auth.py"], TODOS, []),
        ([".github/workflows/ci.yml"], TODOS, TODOS),
        ([".github/scripts/ci.py"], TODOS, TODOS),
        ([".dockerignore"], [], TODOS),
        (["README.md", "docs/README.md", "services/ms-cuidadores/README.md"], [], []),
        (["services/ms-borrado/manage.py", "services/_plantilla/manage.py"], [], []),
        ([], [], []),
    ],
)
def test_detectar(cambiados, probar, construir):
    assert detectar(cambiados, TODOS) == (probar, construir)


def test_un_servicio_nuevo_se_encuentra_solo(tmp_path):
    for nombre in ("_plantilla", "ms-auth", "ms-retiros"):
        (tmp_path / "services" / nombre).mkdir(parents=True)
        (tmp_path / "services" / nombre / "manage.py").touch()
    assert servicios_existentes(tmp_path) == ["ms-auth", "ms-retiros"]


def _needs(servicios='["ms-auth"]', imagenes='["ms-auth"]', **resultados):
    jobs = {j: {"result": "success", "outputs": {}} for j in (*OBLIGATORIOS, "servicio", "imagen", "dependencias")}
    jobs["detectar"]["outputs"] = {"servicios": servicios, "imagenes": imagenes}
    for job, resultado in resultados.items():
        jobs[job]["result"] = resultado
    return jobs


def test_todo_en_verde():
    assert problemas(_needs(), "pull_request") == []


@pytest.mark.parametrize("job", [*OBLIGATORIOS, "servicio", "imagen", "dependencias"])
@pytest.mark.parametrize("resultado", ["failure", "cancelled", "skipped"])
def test_nada_que_debia_correr_se_omite_ni_falla(job, resultado):
    assert problemas(_needs(**{job: resultado}), "pull_request") == [f"{job}: {resultado}"]


def test_omisiones_previstas():
    needs = _needs(servicios="[]", imagenes="[]", servicio="skipped", imagen="skipped", dependencias="skipped")
    assert problemas(needs, "push") == []


def test_si_falla_la_deteccion_no_pasa():
    needs = _needs(detectar="failure", servicio="skipped", imagen="skipped")
    needs["detectar"]["outputs"] = {}
    assert problemas(needs, "pull_request") == ["detectar: failure", "servicio: skipped", "imagen: skipped"]


def test_un_job_ausente_no_pasa():
    needs = _needs()
    del needs["bandit"]
    assert problemas(needs, "pull_request") == ["bandit: ausente"]
