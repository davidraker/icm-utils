# icm-utils

Libraries shared by the interoperability control modules. Each directory is its own Poetry project and its own
distribution on PyPI, named like the directory; all of them install into the `icm` namespace package, the way
VOLTTRON's packages share `volttron`:

| Directory and distribution         | Import package          | What it holds                                                   |
|------------------------------------|-------------------------|-----------------------------------------------------------------|
| `interop-cm-lib-transforms`        | `icm.transforms`        | transform functions, the pattern grammar, value transforms      |
| `interop-cm-lib-resources`         | `icm.resources`         | resource models, resource clients, wire codecs, OpenFMB headers |
| `interop-cm-lib-models-sunspec`    | `icm.models.sunspec`    | SunSpec information models as pydantic classes                  |
| `interop-cm-lib-models-ieee1815-2` | `icm.models.ieee1815_2` | IEEE 1815.2 (DNP3) point models                                 |
| `interop-cm-lib-models-ieee2030-5` | `icm.models.ieee2030_5` | IEEE 2030.5 (SEP2) models                                       |
| `interop-cm-lib-models-openfmb`    | `icm.models.openfmb`    | OpenFMB profile models                                          |

`interop-cm-lib-resources` depends on `interop-cm-lib-transforms`; the model packages depend on pydantic only and on
nothing else here. Nothing depends on VOLTTRON except the resource clients, which are an extra:
`pip install interop-cm-lib-resources[volttron]`.

`icm` and `icm.models` are namespace packages (PEP 420): no project ships an `icm/__init__.py` or an
`icm/models/__init__.py`, and none ever may, or every other member of the namespace stops importing.

## Working on several at once

Each project is built, tested and published on its own:

```sh
cd interop-cm-lib-transforms && poetry install && poetry run pytest
cd interop-cm-lib-resources && poetry install --all-extras && poetry run pytest
```

To develop against the siblings instead of released versions, install them editable into one environment first:

```sh
pip install -e interop-cm-lib-transforms -e "interop-cm-lib-resources[openfmb,volttron]" \
            -e interop-cm-lib-models-sunspec -e interop-cm-lib-models-ieee1815-2 \
            -e interop-cm-lib-models-ieee2030-5 -e interop-cm-lib-models-openfmb
```

Editable installs of several members merge into one `icm` namespace at import time.

## Publishing

Each project is released on its own, by pushing a tag named `<project>-v<version>`, for example
`interop-cm-lib-transforms-v1.1.0` or `interop-cm-lib-models-sunspec-v1.1.0`. The `Publish to PyPI` workflow resolves
the project directory from the tag, checks that the version in that directory's `pyproject.toml` matches, builds the
sdist and wheel, runs `twine check`, and uploads them through PyPI trusted publishing from the `pypi` environment. Each
PyPI project must list this repository, the `publish.yml` workflow and the `pypi` environment as a trusted publisher.
Install order for consumers only matters in one place: `interop-cm-lib-resources` requires
`interop-cm-lib-transforms`, so publish transforms first.

The same can be done by hand from the project's directory with `poetry build` and `poetry publish`.
