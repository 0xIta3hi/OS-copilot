# OS Copilot

OS Copilot is a single-shot Python CLI agent that translates natural-language requests into validated JSON tool calls via [OpenRouter](https://openrouter.ai/) and executes them through an isolated plugin registry. The default active plugin provides read-only local filesystem inspection confined to a configurable root directory.

## What Is Implemented vs. Local Deployment Demonstration

To keep expectations clear:

- **Actually implemented in this repository**:
  - Single-turn natural-language to JSON tool routing via OpenRouter (`llm_client.py`, `main.py`).
  - Modular `LLMClient` protocol so inference providers can be swapped without modifying plugins or orchestration.
  - Strict plugin registry (`plugin_registry.py`) with parameter-signature and type validation.
  - Read-only `LocalFileSystem` plugin (`plugins/local_files.py`) with configurable `FILESYSTEM_ROOT`, path-traversal protection, symlink-escape protection, and UTF-8 / file-size limits.
  - Automated unit tests (`tests/`) covering the registry, filesystem restrictions, JSON command parsing, and mocked OpenRouter HTTP responses.
  - Production-hardened containerization (`Dockerfile`, `.dockerignore`, `compose.yaml`), GitHub Actions CI/CD (`.github/workflows/ci.yml`), and Kubernetes `Job` manifests (`k8s/`).
- **Demonstrated through local deployment (not full cloud/GUI product)**:
  - Containerized execution via Docker / Docker Compose against a read-only `sample-data/` mount.
  - Kubernetes batch workload execution via a `batch/v1` `Job` (intended for local clusters such as `kind`, `minikube`, or Docker Desktop Kubernetes, rather than claiming production EKS/GKE deployment).
  - Desktop GUI, global hotkey listener, multi-turn conversation memory, and active GitHub/email/Discord plugins remain unimplemented.

---

## Architecture

```text
+-------------------------------------------------------------------+
|  Caller (CLI / Docker / Docker Compose / Kubernetes Job)          |
|  Passes prompt (arg or OS_COPILOT_PROMPT) + env configuration     |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
|  main.py (Orchestrator)                                           |
|  - Loads env config & configures structured logging               |
|  - Builds system prompt from PluginRegistry.describe()            |
|  - Parses & validates JSON command from LLM                       |
+----------------+----------------------------------+---------------+
                 |                                  |
                 v                                  v
+--------------------------------+   +------------------------------+
|  llm_client.py                 |   |  plugin_registry.py          |
|  - LLMClient Protocol          |   |  - PluginRegistry            |
|  - OpenRouterClient (httpx)    |   |  - Checks tool exists        |
|  - OPENROUTER_API_KEY / MODEL  |   |  - Validates signature/types |
+----------------+---------------+   +--------------+---------------+
                 |                                  |
                 v                                  v
         OpenRouter API                 plugins/local_files.py
  (/api/v1/chat/completions)            - LocalFileSystem (read-only)
                                        - Confined to FILESYSTEM_ROOT
                                        - file_search / open_file /
                                          file_system_manipulation
```

### Authentication Boundary

Per [PLUGIN_ARCHITECTURE.md](PLUGIN_ARCHITECTURE.md), plugins are decoupled from LLM authentication:

- `llm_client.py` handles `OPENROUTER_API_KEY` and HTTP transport.
- `plugins/local_files.py` has no access to API credentials and only exposes read-only filesystem methods.

---

## Application Execution Flow

1. `main.py` loads `.env` if present (without overwriting existing environment variables) and initializes logging (`LOG_LEVEL`, default `INFO`).
2. It reads the prompt from the CLI argument or `OS_COPILOT_PROMPT` (exiting with code `2` if missing).
3. `plugin_loaded.get_plugin_registry()` initializes `PluginRegistry` with `LocalFileSystem` rooted at `FILESYSTEM_ROOT` (falling back to the user's home directory if unset).
4. `OpenRouterClient` sends the system prompt (containing registered tool descriptions) and user prompt to `OPENROUTER_BASE_URL/chat/completions` using `OPENROUTER_MODEL` and `OPENROUTER_TIMEOUT`.
5. `parse_command()` strips optional Markdown code fences, parses JSON, and enforces `{"tool": "<str>", "parameters": <dict>}`.
6. If `tool == "none"`, `main.py` prints `{"tool": "none", "result": null}` and exits `0`.
7. Otherwise, `PluginRegistry.execute()` verifies the tool is registered and validates all parameter names and primitive value types against the handler's Python signature before invoking the plugin.
8. The result is printed as JSON to `stdout` and the process exits cleanly (`0` on success, `1` on configuration, API, parsing, or tool execution errors).

---

## Configuration

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `OPENROUTER_API_KEY` | Yes | — | OpenRouter bearer token. Never commit this value. |
| `OPENROUTER_MODEL` | No | `openai/gpt-4o-mini` | OpenRouter model identifier. |
| `OPENROUTER_TIMEOUT` | No | `30.0` | HTTP request timeout in seconds. |
| `OPENROUTER_BASE_URL` | No | `https://openrouter.ai/api/v1` | OpenRouter API base URL. |
| `FILESYSTEM_ROOT` | No | `$HOME` (`/data` in Docker/K8s) | Directory confining `LocalFileSystem`. |
| `OS_COPILOT_PROMPT` | No | — | Prompt used when no CLI positional argument is passed. |
| `LOG_LEVEL` | No | `INFO` | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |

---

## Local Development

### 1. Create a Virtual Environment and Install Dependencies

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements-dev.txt
```

### 2. Configure Environment Variables

Copy `.env.example` to `.env` (`.env` is gitignored) or export variables directly in your shell:

```bash
cp .env.example .env
# Edit .env and set OPENROUTER_API_KEY
```

### 3. Run the Application Locally

```bash
export OPENROUTER_API_KEY="sk-or-your-key"
export FILESYSTEM_ROOT="./sample-data"
python main.py "Find the Dockerfile in the workspace"
```

Or using `OS_COPILOT_PROMPT`:

```bash
OS_COPILOT_PROMPT="List files in the root directory" python main.py
```

### 4. Run Automated Tests

```bash
pytest -v
```

All 37 unit tests run offline using `httpx.MockTransport` and stubbed LLM clients.

---

## Docker Build and Run

### Build the Image

```bash
docker build -t os-copilot:local .
```

### Run as a Single-Shot CLI Container

Mount only a dedicated read-only directory (for example `./sample-data`) to `/data` and pass `OPENROUTER_API_KEY` via environment variable:

```bash
docker run --rm \
  --read-only \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  -e OPENROUTER_API_KEY="$OPENROUTER_API_KEY" \
  -e OPENROUTER_MODEL="openai/gpt-4o-mini" \
  -e FILESYSTEM_ROOT="/data" \
  -v "$(pwd)/sample-data:/data:ro" \
  os-copilot:local "Find the Dockerfile in the workspace"
```

The container runs as non-root user `appuser` (UID `10001`), requires no local Ollama service, exposes no ports, and exits after printing the JSON result.

---

## Docker Compose

[compose.yaml](compose.yaml) runs OS Copilot as a single-shot container with a read-only mount (`./sample-data:/data:ro`), read-only container root filesystem, dropped Linux capabilities, and no exposed ports.

### Provide the API Key Securely

Do not hardcode `OPENROUTER_API_KEY` in `compose.yaml`. Either export it in your shell:

```bash
export OPENROUTER_API_KEY="sk-or-your-key"
docker compose run --rm os-copilot "List the files in the root directory"
```

Or pass an untracked `.env` file explicitly:

```bash
docker compose --env-file .env run --rm os-copilot "Read notes.txt in docs"
```

To run with the default `OS_COPILOT_PROMPT` from `compose.yaml`:

```bash
docker compose up --abort-on-container-exit
docker compose down
```

---

## Kubernetes Deployment (Batch `Job`)

OS Copilot is a single-shot CLI workload, not an HTTP server. [k8s/job.yaml](k8s/job.yaml) models it as a `batch/v1` `Job` without a `Service` or `Ingress`.

### Manifests

- [k8s/configmap.yaml](k8s/configmap.yaml): Non-sensitive runtime configuration (`os-copilot-config`) and a small read-only test directory (`os-copilot-sample-data`).
- [k8s/secret.example.yaml](k8s/secret.example.yaml): Template showing the `os-copilot-secret` structure (never commit real credentials).
- [k8s/job.yaml](k8s/job.yaml): `Job` running as non-root (`10001`), read-only root filesystem, `RuntimeDefault` seccomp, dropped capabilities, CPU/memory requests and limits, `restartPolicy: Never`, `backoffLimit: 2`, and `ttlSecondsAfterFinished: 300`.

### Deploy to a Local Cluster (e.g., `kind` or `minikube`)

1. Build and load the image into your local cluster:

   ```bash
   docker build -t os-copilot:local .

   # If using kind:
   kind load docker-image os-copilot:local

   # If using minikube:
   # minikube image load os-copilot:local
   ```

   > **Image Pull Note:** `k8s/job.yaml` sets `image: os-copilot:local` and `imagePullPolicy: IfNotPresent` for local clusters. If deploying from GHCR (`ghcr.io/<owner>/<repo>:sha-<short>`), update `image:` in `k8s/job.yaml` and uncomment `imagePullSecrets` if the package is private:
   >
   > ```bash
   > kubectl create secret docker-registry ghcr-pull-secret \
   >   --docker-server=ghcr.io \
   >   --docker-username="<github-username>" \
   >   --docker-password="<ghcr-read-pat>"
   > ```

2. Create the Kubernetes Secret directly from your shell (avoiding plain-text secret files on disk):

   ```bash
   kubectl create secret generic os-copilot-secret \
     --from-literal=OPENROUTER_API_KEY="$OPENROUTER_API_KEY"
   ```

3. Apply the ConfigMaps and Job:

   ```bash
   kubectl apply -f k8s/configmap.yaml
   kubectl apply -f k8s/job.yaml
   ```

4. Monitor execution and inspect output logs:

   ```bash
   kubectl get jobs -w
   kubectl logs job/os-copilot-job
   ```

### Cleanup

```bash
kubectl delete -f k8s/job.yaml
kubectl delete -f k8s/configmap.yaml
kubectl delete secret os-copilot-secret
```

---

## GitHub Actions CI/CD

[.github/workflows/ci.yml](.github/workflows/ci.yml) runs on pushes and pull requests to `master` (and `main`):

1. **`test` job**: Sets up Python 3.12, installs `requirements-dev.txt`, and executes `pytest -v`.
2. **`docker` job** (`needs: test`):
   - Builds the image with Docker Buildx on both PRs and pushes.
   - Logs in to `ghcr.io` using the built-in `${{ secrets.GITHUB_TOKEN }}` (`packages: write`) and pushes only on pushes to `master`/`main` (never on pull requests).
   - Tags images using `docker/metadata-action` with `sha-<short-sha>`, branch/PR ref tags, and `latest` on the default branch.

---

## Security Considerations

| Area | Control Implemented | Residual Risk / Notes |
| --- | --- | --- |
| **API Key Exposure** | `OPENROUTER_API_KEY` read from env vars or K8s Secret; `.env` and `k8s/secret.yaml` ignored by `.gitignore` and `.dockerignore`; key never logged. | Local `.env` files are plain text on disk; rotate keys if exposed. |
| **Path Traversal** | `LocalFileSystem._resolve()` rejects absolute paths, `~`, null bytes, `..` escapes, and symlinks resolving outside `FILESYSTEM_ROOT`. | Mounting `$HOME` exposes user files if `FILESYSTEM_ROOT` is left at its default locally. Always set `FILESYSTEM_ROOT` explicitly. |
| **Filesystem Permissions** | Plugin is strictly read-only; Docker Compose and Kubernetes mount `/data` with `:ro` / `readOnly: true` and drop all capabilities. | None within `LocalFileSystem`; future write plugins would require separate controls. |
| **Non-Root Container** | `Dockerfile` creates and switches to `appuser` (UID `10001`); Kubernetes enforces `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`. | `hostPath` volumes (if enabled manually) still depend on host directory permissions. |
| **Data Sent to External LLM** | Only the system prompt (tool names/descriptions) and the user's prompt are sent to OpenRouter; file contents stay local in stdout. | Prompts themselves are sent to OpenRouter. If multi-turn feedback is added later, local file contents would be sent to the third-party provider. |
| **Unsafe Model Arguments** | `PluginRegistry` blocks unregistered tools, unexpected parameter keys, missing required args, booleans/lists/dicts/nulls, and `open_file` caps reads at 1 MiB. | Prompt injection in untrusted prompts could still trigger valid read-only tool calls within `FILESYSTEM_ROOT`. |
| **Dependencies & Image Hygiene** | Removed unused GUI/Windows/Ollama deps (`customtkinter`, `keyboard`, `ollama`); `requirements.txt` contains only `httpx==0.28.1`; slim base image + explicit `COPY`. | Periodic dependency/base-image vulnerability scanning (e.g., Trivy/Dependabot) is not configured yet. |
| **Git Secret Hygiene** | Checked `git log` — `.env` has zero commits in history. | Legacy `plugins/github.py` is unused and excluded from the registry. |

---

## Troubleshooting

- **`OPENROUTER_API_KEY environment variable is required and not set`**: Export `OPENROUTER_API_KEY` in your shell, pass `--env-file .env` to Docker Compose, or verify `os-copilot-secret` exists in Kubernetes.
- **`No prompt provided` (exit code `2`)**: Pass a prompt string as a CLI argument (`python main.py "..."`) or set `OS_COPILOT_PROMPT`.
- **`Configured filesystem root does not exist`**: Ensure `FILESYSTEM_ROOT` points to an existing directory (and in Docker/Compose, verify your volume mount matches `/data`).
- **`OpenRouter API returned HTTP 401` / `429` / timeout**: Verify your API key, model slug (`OPENROUTER_MODEL`), network egress, or increase `OPENROUTER_TIMEOUT`.
- **Kubernetes `ErrImageNeverPull` or `ImagePullBackOff`**: Load `os-copilot:local` into your local cluster (`kind load` / `minikube image load`) or configure a valid GHCR image tag and `imagePullSecrets`.

---

## Known Limitations

- **Single-turn execution**: The agent selects and executes one tool call per invocation and prints the result; it does not summarize tool output with a second LLM call.
- **No automated live-API integration test**: CI tests mock HTTP transport (`httpx.MockTransport`) so CI stays deterministic and secret-free.
- **Legacy unused files retained**: `file_search.py`, `listener.py`, `plugins/github.py`, and `ship-it.sh` remain from the original repository and are not used by `main.py`.
- **Local Kubernetes target**: Manifests are designed and documented for single-shot demonstration on local Kubernetes clusters (`kind`/`minikube`), not production multi-tenant clusters.


![Output capture](image.png)

## Output
![Output capture](image-1.png)