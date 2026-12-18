"""Configuración leída desde variables de entorno o desde el archivo .env."""
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Sin valor por defecto: la app no arranca con una clave débil o ausente.
    secret_key: str = Field(min_length=32)
    database_url: str = "sqlite:///./jovenes.db"
    access_token_minutes: int = 720
    timezone: str = "America/Bogota"
    cors_origins: str = "http://localhost:5173"
    # Si tiene valor, solo puede registrarse quien lo conozca.
    invite_code: str = ""


settings = Settings()
