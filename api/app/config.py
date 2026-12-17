"""Runtime settings. Everything comes from the environment (or radai/.env); nothing secret is in code."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

RADAI_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(RADAI_ROOT / ".env",), extra="ignore")

    # Storage
    database_url: str = "postgresql+psycopg://radai:radai@127.0.0.1:5432/radai"
    db_pool_size: int = 5  # small on Cloud SQL f1-micro, which is shared with other CarePlix services
    orthanc_url: str = "http://127.0.0.1:8042"
    orthanc_public_url: str = "http://127.0.0.1:3000/orthanc"  # browser path to Orthanc (via the web proxy)
    orthanc_auth: str = ""  # "google": private Cloud Run service, send an ID token
    orthanc_user: str = "radai"
    orthanc_password: str = "radai"
    webhook_token: str = "change-me"  # shared secret Orthanc's Lua hook sends with new-study events

    # Which engines run. Comma separated: xrv,raddino,medsiglip,tb,medgemma,gemini,hear
    radai_models: str = "xrv,xraydar,raddino,medsiglip,tb,medgemma,gemini,hear"
    device: str = ""  # cuda | mps | cpu; auto when empty

    # MedGemma 2 behind any OpenAI-compatible server (llama.cpp locally, vLLM on a GPU)
    medgemma_url: str = "http://127.0.0.1:8095/v1"
    medgemma_model: str = "medgemma-2-e4b"
    medgemma_api_key: str = ""
    medgemma_timeout_s: float = 240
    medgemma_auth: str = ""  # "google": private Cloud Run service, send an ID token
    # Model panel: MedGemma variants (router model ids) that can be asked for an independent TB read on demand
    medgemma_readers: str = "medgemma-2-e4b"

    # Gemini: API key locally, or Vertex AI (service account) on Google Cloud
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_location: str = "us"  # Vertex AI US multi-region endpoint: keeps requests in the US
    google_genai_use_vertexai: bool = False
    google_cloud_project: str = ""
    google_cloud_location: str = "us-central1"

    # Model ids
    xrv_weights: str = "densenet121-res224-all"
    medsiglip_id: str = "google/medsiglip-448"
    raddino_id: str = "microsoft/rad-dino"
    hear_id: str = "google/hear-pytorch"  # cough embeddings (Google HeAR, HAI-DEF terms)
    xraydar_id: str = "dnamodel/xraydar-cv"  # 37 chest X-ray findings (X-Raydar)
    # CT service (radai-ct): head CT and chest CT modules. Empty = CT studies are stored but not analysed.
    ct_url: str = ""
    ct_auth: str = ""  # "google": private Cloud Run service, send an ID token
    ct_timeout_s: float = 900
    # pacs: the CT service pulls the series from Orthanc by id (no 32 MB Cloud Run request cap); upload: post bytes
    ct_source: str = "upload"
    # Cloud Run: run each analysis inside a request the API sends to itself (SELF_URL), so the instance counts as
    # busy until it finishes; a background thread alone is cut off when no requests arrive (seen at ~17 minutes)
    self_url: str = ""
    self_auth: str = ""  # "google": send an ID token for the API's own URL
    max_audio_mb: int = 10
    # Trained artifacts (TB heads) and the accuracy report; on Cloud Run these live in the models bucket
    artifacts_dir: Path = RADAI_ROOT / "training" / "tb" / "artifacts"
    accuracy_path: Path = RADAI_ROOT / "training" / "eval" / "accuracy.json"

    # CarePlix Engine. clinical: only models that pass licence + performance gates drive triage and reports.
    # research (sandbox default): best available model is used, and anything not gate-passing is labelled.
    engine_mode: str = "research"
    # Who reads this deployment. internal: the CarePlix team sees every model, gate, operating point and research
    # output (in the AI details tab and the AI models pages). customer: clinical wording only, from models that passed
    # the performance gate; research outputs never set priority or feed the draft, and no model, dataset or vendor
    # is named. Anything else is treated as customer (fail closed).
    audience: str = "internal"
    # Accounts at these domains may switch between the two views (the web app's "Customer view" switch); every
    # other signed-in account always reads as a customer.
    internal_domains: str = "careplix.com"

    # Behaviour
    auto_analyze: bool = True  # analyze studies that arrive in Orthanc from a modality/PACS
    write_back_to_pacs: bool = True  # store the AI heatmap as a Secondary Capture series in the study
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    max_upload_mb: int = 50
    # Optional product areas, comma separated. "screening" turns on the Phase 2 community screen (symptoms + cough
    # on a phone); off by default, so RadAI is a radiologist reading tool and the screening endpoints answer 404.
    features: str = ""

    @property
    def screening_on(self) -> bool:
        return "screening" in {f.strip() for f in self.features.split(",")}

    @property
    def enabled(self) -> set[str]:
        return {m.strip() for m in self.radai_models.split(",") if m.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
