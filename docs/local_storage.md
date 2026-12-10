# RecoSmart — Local Storage & Cache Configuration

When developing RecoSmart on a machine where the system drive (`C:`) has limited free space, Python package caches, PyTorch/Hugging Face model downloads, and local Ollama models can be redirected to a secondary drive (such as `E:`) using environment variables.

## 1. Local Directory Layout

Create the following directories inside your local workspace root (`<PROJECT_ROOT>`, for example `E:\RecoSmart`):

- `<PROJECT_ROOT>\_cache\pip` — `pip` download/wheel cache
- `<PROJECT_ROOT>\_cache\torch` — PyTorch cache (`TORCH_HOME`)
- `<PROJECT_ROOT>\_cache\tmp` — optional temporary directory for large package installations
- `<PROJECT_ROOT>\_models\huggingface` — Hugging Face cache root (`HF_HOME`)
- `<PROJECT_ROOT>\_models\ollama` — Ollama model storage (`OLLAMA_MODELS`)

`/_cache/` and `/_models/` are excluded in the root `.gitignore` so local caches and downloaded models are never committed to Git.

## 2. Windows User-Level Environment Variables

To persist these paths for future PowerShell sessions, IDEs, and background tools without modifying system-wide (`HKLM`) settings or committing machine-specific paths to the repository, set Windows User-level environment variables:

```powershell
[Environment]::SetEnvironmentVariable('PIP_CACHE_DIR',         '<PROJECT_ROOT>\_cache\pip',             'User')
[Environment]::SetEnvironmentVariable('HF_HOME',               '<PROJECT_ROOT>\_models\huggingface',    'User')
[Environment]::SetEnvironmentVariable('HUGGINGFACE_HUB_CACHE', '<PROJECT_ROOT>\_models\huggingface\hub','User')
[Environment]::SetEnvironmentVariable('TORCH_HOME',            '<PROJECT_ROOT>\_cache\torch',           'User')
[Environment]::SetEnvironmentVariable('OLLAMA_MODELS',         '<PROJECT_ROOT>\_models\ollama',         'User')
```

> **Note:** Open a new terminal (or restart your IDE/agent session if needed) for already-running parent processes to inherit updated Windows User-level environment variables.

## 3. Temporary `TEMP` / `TMP` Override During Large Installs

Windows `TEMP` and `TMP` should remain at their default system-user locations permanently. When installing large packages (such as `torch` or `sentence-transformers`), override `TEMP` and `TMP` **for that installation shell only** so wheel extraction also uses the secondary drive:

```powershell
$env:TEMP = '<PROJECT_ROOT>\_cache\tmp'
$env:TMP  = '<PROJECT_ROOT>\_cache\tmp'
.\.venv\Scripts\python.exe -m pip install <package>
```
