
import cv2
import httpx

from backend.core.face_recognition import FaceRecognizer


API_URL = "http://127.0.0.1:8000"

TEST_IMAGES = [
    "models/test-images/yassinphoto.jpeg",
    "models/test-images/yassin3.jpg",
    "models/test-images/ck.jpg",
    "models/test-images/aliimage.jpeg",
    "models/test-images/alii2.jpeg",
    "models/test-images/ali3.jpeg",
]


def get_database_embeddings():
    """Retrieve active driver embeddings from FastAPI."""

    response = httpx.get(
        f"{API_URL}/face-embeddings/recognition",
        timeout=15.0,
    )

    response.raise_for_status()

    return response.json()


def main():
    print("\n========== DATABASE RECOGNITION TEST ==========\n")

    # Initialize recognition engine.
    face_recognizer = FaceRecognizer(threshold=0.363)

    # Retrieve embeddings from the database.
    print("[1] Retrieving registered embeddings...")

    records = get_database_embeddings()

    if not records:
        print("No active embeddings found in the database.")
        return

    face_recognizer.load_database_embeddings(records)

    # Test each image.
    print("\n[2] Testing images...\n")

    for image_path in TEST_IMAGES:

        print(f"Testing: {image_path}")

        image = cv2.imread(image_path)

        if image is None:
            print("ERROR: Could not load image.")
            print("-" * 50)
            continue

        result = face_recognizer.recognize(image)

        if result["recognized"]:
            print("RESULT: RECOGNIZED")
            print(f"Driver ID: {result['driver_id']}")
            print(f"Similarity: {result['score']:.4f}")
        elif result["score"] is None:
            print("RESULT: NO FACE OR NO REGISTERED EMBEDDINGS")
        else:
            print("RESULT: UNKNOWN DRIVER")
            print(f"Best similarity: {result['score']:.4f}")

        print("-" * 50)


if __name__ == "__main__":
    main()
