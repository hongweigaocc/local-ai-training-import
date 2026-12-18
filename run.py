import os

import uvicorn


if __name__ == "__main__":
    uvicorn.run(
        "training_import.server:app",
        host=os.getenv("IMPORT_HOST", "0.0.0.0"),
        port=int(os.getenv("IMPORT_PORT", "8100")),
        reload=False,
    )
