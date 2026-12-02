import cv2
import numpy as np
from pathlib import Path

# =========================
# MODEL PATHS
# =========================

YUNET_MODEL = "models/face_detection_yunet_2023mar.onnx"
SFACE_MODEL = "models/face_recognition_sface_2021dec.onnx"

# =========================
# TEST IMAGES
# =========================

IMAGE_1 = "C:\\Users\\yalse\\OneDrive\\Desktop\\Driver-Monitoring-System\\models\\test-images\\aliimage.jpeg"
IMAGE_2 = "models/test-images/yassin3.jpg"

# =========================
# THRESHOLD
# =========================

THRESHOLD = 0.363

def load_models():
    detector = cv2.FaceDetectorYN.create(
    YUNET_MODEL,
    "",
    (320, 320),
    0.6,
    0.3,
    5000
)

    recognizer = cv2.FaceRecognizerSF.create(
        SFACE_MODEL,
        ""
    )

    return detector, recognizer

def get_embedding(image_path, detector, recognizer):

    # Load image
    image = cv2.imread(image_path)

    if image is None:
        raise ValueError(f"Could not load image: {image_path}")

    # Update detector input size
    height, width = image.shape[:2]

    detector.setInputSize((width, height))

    # Detect faces
    _, faces = detector.detect(image)

    if faces is None or len(faces) == 0:
        raise ValueError(f"No face detected in {image_path}")

    # Select the face with the highest detection confidence
    face = max(faces, key=lambda f: f[-1])

    # Align and crop the detected face
    aligned_face = recognizer.alignCrop(image, face)

    # Generate embedding
    embedding = recognizer.feature(aligned_face)

    print(f"\nImage: {image_path}")
    print(f"Face confidence: {face[-1]:.4f}")
    print(f"Embedding shape: {embedding.shape}")

    return embedding

def compare_faces(image_1, image_2):

    detector, recognizer = load_models()

    # Generate embeddings
    embedding_1 = get_embedding(
        image_1,
        detector,
        recognizer
    )

    embedding_2 = get_embedding(
        image_2,
        detector,
        recognizer
    )

    # Compare using cosine similarity
    score = recognizer.match(
        embedding_1,
        embedding_2,
        cv2.FaceRecognizerSF_FR_COSINE
    )

    print("\n" + "=" * 40)
    print("FACE RECOGNITION RESULTS")
    print("=" * 40)

    print(f"Cosine similarity: {score:.4f}")
    print(f"Threshold: {THRESHOLD}")

    if score >= THRESHOLD:
        print("RESULT: SAME PERSON")
    else:
        print("RESULT: DIFFERENT PERSON")

    print("=" * 40)

if __name__ == "__main__":

    compare_faces(
        IMAGE_1,
        IMAGE_2
        
    )
for value in get_embedding(IMAGE_1, *load_models()).ravel():
    print(f"{value},")
