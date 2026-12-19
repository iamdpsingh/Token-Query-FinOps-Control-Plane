from __future__ import annotations

import pytest
from pydantic import ValidationError

from finops.api.settings import Settings


def test_settings_defaults_to_local_zero_cost_mode() -> None:
    settings = Settings.model_validate({})
    assert settings.cloud_provider == "local"
    assert settings.llm_backend == "mock"
    assert settings.log_prompt_content is False
    assert settings.default_cache_similarity_tau == 0.93
    assert settings.is_upstream_host_allowed("localhost") is True
    assert settings.is_upstream_host_allowed("169.254.169.254") is False


def test_settings_forbids_prompt_logging_in_production() -> None:
    with pytest.raises(ValidationError, match="log_prompt_content"):
        Settings.model_validate(
            {
                "environment": "production",
                "log_prompt_content": True,
            }
        )


def test_settings_requires_gcp_project_id_when_cloud_provider_is_gcp() -> None:
    with pytest.raises(ValidationError, match="gcp_project_id"):
        Settings.model_validate(
            {
                "cloud_provider": "gcp",
                "gcp_project_id": "",
            }
        )

    gcp_settings = Settings.model_validate(
        {
            "cloud_provider": "gcp",
            "gcp_project_id": "my-finops-prod",
        }
    )
    assert gcp_settings.cloud_provider == "gcp"
    assert gcp_settings.gcp_project_id == "my-finops-prod"


def test_settings_parses_comma_separated_allowed_upstream_hosts() -> None:
    settings = Settings.model_validate(
        {
            "allowed_upstream_hosts": "api.openai.com, us-central1-aiplatform.googleapis.com",
        }
    )
    assert settings.is_upstream_host_allowed("api.openai.com") is True
    assert settings.is_upstream_host_allowed("us-central1-aiplatform.googleapis.com") is True
    assert settings.is_upstream_host_allowed("evil.internal") is False
