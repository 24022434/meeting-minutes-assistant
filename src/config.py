from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str
    log_level: str = "INFO"
    request_timeout_seconds: float = 30
    database_url: str
    ai_api_url: str
    ai_api_key: str
    ai_model: str
    integration_api_url: str
    integration_api_token: str
    redis_url: str
    minio_endpoint: str
    minio_access_key: str
    minio_secret_key: str
    minio_bucket: str
    milvus_uri: str
    milvus_collection: str
    rabbitmq_url: str

    model_config = SettingsConfigDict(case_sensitive=False)


settings = Settings()
