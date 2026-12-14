from fastapi import FastAPI

app = FastAPI(
    title="AI Attendance Platform API",
    version="0.1.0",
    description="Backend API for the AI-powered attendance platform.",
)


@app.get("/health", tags=["Health"])
async def health_check():
    return {"status": "healthy"}
