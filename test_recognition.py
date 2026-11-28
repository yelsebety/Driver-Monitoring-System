
import cv2
import numpy as np
import sys
from pathlib import Path


# Project paths
PROJECT_ROOT = Path(__file__).resolve().parent

YUNET_MODEL = (
    PROJECT_ROOT / "models" / "face_detection_yunet_2023mar.onnx"
)

SFACE_MODEL = (
    PROJECT_ROOT / "models" / "face_recognition_sface_2021dec.onnx"
)


def generate_embedding(image_path):

    # 1. Load the image
    image = cv2.imread(str(image_path))

    if image is None:
        raise ValueError(f"Could not read image: {image_path}")

    height, width = image.shape[:2]

    # 2. Load YuNet face detector
    detector = cv2.FaceDetectorYN.create(
        str(YUNET_MODEL),
        "",
        (320, 320),
        0.7,
        0.3,
        5000
    )

    detector.setInputSize((width, height))

    # 3. Detect faces
    _, faces = detector.detect(image)

    if faces is None or len(faces) == 0:
        print("No face detected.")
        return None

    if len(faces) > 1:
        print("Multiple faces detected. Use an image with one face.")
        return None

    print("Face detected successfully!")

    # 4. Load SFace recognizer
    recognizer = cv2.FaceRecognizerSF.create(
        str(SFACE_MODEL),
        ""
    )

    # 5. Align and crop the detected face
    aligned_face = recognizer.alignCrop(image, faces[0])

    # 6. Generate facial embedding
    embedding = recognizer.feature(aligned_face)

    # 7. Display results
    print("\nRecognition results:")
    print("Embedding shape:", embedding.shape)
    print("Embedding dimensions:", embedding.shape[1])
    print("First 10 values:", embedding[0][:10])

    return embedding


if __name__ == "__main__":

    if len(sys.argv) < 2:
        print("Usage: python test_recognition.py path/to/image.jpg")
        sys.exit(1)

    image_path = Path(sys.argv[1])

    embedding = generate_embedding(image_path)

    if embedding is not None:
        print("\nEmbedding generated successfully!")
