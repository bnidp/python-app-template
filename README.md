# python-app-template

A template repository for a Python 3.15 service with FastAPI on the bnidp platform:
JSON logs, `/healthz`, `/readyz`, Prometheus metrics on a port of their own, one example route, a non-root image
without a shell for linux/amd64 and linux/arm64, Helm values for the platform chart and thin CI callers.

It is built and tested against LearnKube's
[Kubernetes production readiness checklist](https://learnkube.com/production-best-practices) of 40 items:
[what the template does, what the platform does and what is left to you](https://github.com/bnidp/platform/blob/main/docs/production-readiness.md).

## What is in it

| Path | What |
|---|---|
| `service/` | The service. `config.py`: every setting is a required environment variable. `app.py`: `/healthz`, `/readyz`, `/v1/hello`. `observe.py`: limits, metrics, log line and request ID around all of them. `metrics.py`: `/metrics` on `METRICS_PORT` only. `server.py`: uvicorn with timeouts and an orderly shutdown. |
| `Containerfile` | Multi-stage: uv installs Python and the packages, `gcr.io/distroless/cc-debian13:nonroot` runs them, both pinned by digest, user 65532. No pip, no uv. |
| `uv.lock`, `.python-version` | Every package with its checksum, and the interpreter. |
| `deploy/values.yaml`, `values-{preview,staging,prod}.yaml` | Values of `charts/app`. No image tag, host or platform label: the platform provides them. |
| `mise.toml` | Tools and the tasks `dev`, `test`, `lint`, `fmt`, `image`, `conformance`. |
| `.github/workflows/` | `ci`, `preview`, `release` call the reusable workflows of `bnidp/.github`; `release-please` makes release PRs and starts `release`. |

Every setting `<NAME>` can come from a file that `<NAME>_FILE` names. Use that for secrets.

## Development

```sh
mise install && lefthook install
mise run dev          # PORT 8080, metrics on 9090
mise run test
mise run lint         # ruff, mypy, uv audit, licences, toolchain match
mise run fmt
mise run image        # linux/arm64 image <directory>:dev
mise run conformance  # the image, run as the platform runs it; needs docker
```

## A new app

Nothing in here has to be renamed. The platform creates the repository from this template when an app
enters its [catalog](https://github.com/bnidp/platform/blob/main/docs/onboarding.md): it sets the settings,
the label `preview` and `.github/CODEOWNERS`, which this template therefore does not have. The name of the
app is the name of the repository. The package is called `service` in every app; rename it if you like.

Replace this README with your own. When `/v1/hello` goes, give the task `conformance` in `mise.toml` another
request of the app.

## A database

`database: {postgres: {}}` in `deploy/values.yaml` makes one. What the code needs is a diff in
[docs/database.md](docs/database.md): `git apply docs/database.md`.

## Traces

Every request but the probes has a span, and its lines in the log have the `trace_id`. The platform says where spans go
(`OTEL_EXPORTER_OTLP_ENDPOINT`); without that, as on a laptop, there are none. `service/traces.py` makes them.
When the app calls another one, hand the trace on: `TraceContextTextMapPropagator().inject(headers)`.
[Traces on the platform](https://github.com/bnidp/platform/blob/main/docs/contracts.md#traces).

## Resources

The request is the limit. It fits this template, not your app: measure, then set it. Python has no heap limit: a
process that needs more is killed. One process uses one CPU: more replicas, not more CPU or more workers, make it
faster.

Write `async def` handlers and await what they wait for: the timeout of a request ends them. A `def` handler runs in
a thread, which nothing can end.

## The image

| Runtime | Compressed, MB | Known vulnerabilities, critical / high | |
|---|---|---|---|
| CPython of uv on distroless cc (this) | 46 | 0 / 11 | the interpreter of mise, so a laptop and the image have the same |
| `gcr.io/distroless/python3-debian13` | 22 without packages | 4 / 69 | Python 3.13 |
| `python:3.15-slim-trixie` | 44 without packages | 2 / 65 | has a shell, apt and pip |

None of these has a fix yet. The scanner sees the interpreter, but not the libraries that are compiled into it, such
as OpenSSL: a new release of Python brings them, and Renovate proposes it.

uvicorn, because it can keep serving after SIGTERM and end every connection with its answer meanwhile. It has no
timeout for headers, which `server.py` adds. granian has one, but the same timer ends idle connections, which have to
stay open longer than the gateway keeps them.

## Delivery

- **Pull request**: `ci.yaml` runs `app-ci` (lint, tests, a render of `deploy/`, conformance) and
  `lint-workflows`. With the label `preview` (branches of this repository only), `preview.yaml` builds and
  signs `ghcr.io/bnidp/<app>:pr-<n>-<head sha>`.
- **main**: release-please opens a release PR. Merging it creates the tag `v<version>` and starts
  `release.yaml`.
- **Tag `v*`**: `app-release` builds both platforms, scans, signs and attests the image and only
  then publishes the tag. Kargo discovers the tag and promotes it; nothing here writes to `gitops`.

Commits follow [Conventional Commits](https://www.conventionalcommits.org/).
