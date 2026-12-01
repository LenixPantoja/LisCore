from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict
from fastapi.middleware.cors import CORSMiddleware

class Settings(BaseSettings):
    # App Settings
    APP_NAME: str = "CorelisDB"

    # CORS
    CORS_ORIGINS: List[str] = ["http://localhost:4200", "http://localhost:3000", "http://localhost:8080","http://192.168.200.8:8080", "http://169.58.134.253:8080"]
    ALLOWED_HOSTS: List[str] = [
        "localhost", 
        "127.0.0.1", 
        "192.168.200.8",
        "169.58.134.253",
        "*"
    ]

    # Database connection from .env
    DB_HOST: str
    DB_PORT: str
    DB_USER: str
    DB_PASSWORD: str
    DB_NAME: str

    # Database pool settings
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_RECYCLE: int = 3600

    # Log de queries SQL a archivo (logs/sql_queries.log). Apagado por defecto:
    # loguear cada query tiene costo y no debe quedar prendido en producción.
    SQL_LOG_ENABLED: bool = False

    # Documentación de la API. Se controla desde el .env para poder apagarla en
    # producción: DOCS_ENABLED -> Swagger (/docs), REDOC_ENABLED -> ReDoc (/redoc).
    # Si ambas están apagadas también se oculta el esquema /openapi.json.
    DOCS_ENABLED: bool = True
    REDOC_ENABLED: bool = True

    # Timezone
    TIME_ZONE: str = "America/Bogota"

    # JWT Settings
    SECRET_KEY: str = ">8)d0gDf\$GD9`}ym9%qrU6=p{C=4CPo>t1w5V<P=uoe&YegJ"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # MinIO
    MINIO_ENDPOINT: str
    MINIO_ACCESS_KEY: str
    MINIO_SECRET_KEY: str
    MINIO_SECURE: bool
    MINIO_GRAPHICS_BUCKET: str
    MINIO_SIGNATURES_BUCKET: str
    MINIO_ANNEXE_RESULT_BUCKET: str = "annexedResult"
    MINIO_RESOURCES_BUCKET: str = "resources"
    # Documentos de las órdenes. MinIO no permite guion bajo en el nombre de un bucket
    MINIO_DOCUMENTS_BUCKET: str = "documentos-ordenes"
    # Logo del portal de resultados (objeto dentro del bucket de recursos)
    PORTAL_LOGO_OBJECT: str = "Logo1.png"
    MINIO_PRESIGNED_EXPIRES_HOURS: int
    # Región fija: evita que cada URL presignada consulte la región del bucket por red
    MINIO_REGION: str = "us-east-1"

    # Servicio externo de renderizado de PDF (laboratory-results v2).
    # Corre en el mismo host que este backend; el host se toma del request
    # entrante, solo el puerto se configura aquí.
    PDF_RENDERER_PORT: int = 11500

    # WhatsApp - Evolution API
    WHATSAPP_BASE_URL: str = "http://localhost:11300"
    WHATSAPP_INSTANCE_ID: str = ""
    WHATSAPP_API_KEY: str = ""
    WHATSAPP_DEFAULT_COUNTRY_CODE: str = ""

    # Email - Gmail SMTP (App Password)
    GMAIL_SENDER: str = ""
    GMAIL_APP_PASSWORD: str = ""
    GMAIL_SMTP_HOST: str = "smtp.gmail.com"
    GMAIL_SMTP_PORT: int = 587

    # Gotenberg — headless Chromium PDF service
    GOTENBERG_URL: str = "http://localhost:3000"

    @property
    def DATABASE_URL(self) -> str:
        return f"postgresql+asyncpg://{self.DB_USER}:{self.DB_PASSWORD}@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

settings = Settings()
