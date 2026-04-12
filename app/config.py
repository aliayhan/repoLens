from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # OpenAI
    openai_api_key: str
    openai_chat_model: str = "gpt-4o"
    openai_embedding_model: str = "text-embedding-3-small"
    openai_embedding_dimensions: int = 1536

    # Database
    database_url: str = "postgresql://rcp:rcp@localhost:5432/rcp"

    # Paths
    docs_input_path: str = "./tests/testbed/paperless-ngx/docs"
    repo_path: str = "./tests/testbed/paperless-ngx"
    rejected_path: str = "./REJECTED"
    instructions_path: str = "./instructions"

    # Build
    builder_max_retries: int = 3
    chunk_size: int = 1500
    chunk_overlap: int = 200

    @property
    def docs_input(self) -> Path:
        return Path(self.docs_input_path)

    @property
    def repo(self) -> Path:
        return Path(self.repo_path)

    @property
    def rejected(self) -> Path:
        return Path(self.rejected_path)

    @property
    def instructions(self) -> Path:
        return Path(self.instructions_path)


settings = Settings()
