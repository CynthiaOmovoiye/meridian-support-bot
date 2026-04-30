import os
from dataclasses import dataclass

from dotenv import load_dotenv


load_dotenv()


@dataclass(frozen=True)
class Settings:
    mcp_server_url: str
    openrouter_api_key: str
    openrouter_model: str
    langfuse_public_key: str
    langfuse_secret_key: str
    langfuse_host: str


def get_settings() -> Settings:
    return Settings(
        mcp_server_url=os.getenv(
            "MCP_SERVER_URL",
            "https://order-mcp-74afyau24q-uc.a.run.app/mcp",
        ),
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", ""),
        openrouter_model=os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini"),
        langfuse_public_key=os.getenv("LANGFUSE_PUBLIC_KEY", ""),
        langfuse_secret_key=os.getenv("LANGFUSE_SECRET_KEY", ""),
        langfuse_host=os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com"),
    )

