from fastapi import FastAPI

app = FastAPI(
    title="AndyAI API",
    description="Production AI platform API",
    version="0.1.0",
)


@app.get("/")
async def root():
    return {
        "name": "AndyAI",
        "version": "0.1.0",
        "status": "running",
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy"
    }