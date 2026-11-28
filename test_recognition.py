
import cv2
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

YUNET_MODEL = PROJECT_ROOT / "models/face_detection_yunet_2023mar.onnx"
SFACE_MODEL = PROJECT_ROOT / "models/face_recognition_sface_2021dec.onnx"

IMAGE_DIR = PROJECT_ROOT / "models/test-images"


def generate_embedding(image_path):

    image = cv2.imread(str(image_path))

    if image is None:
        raise ValueError(f"Cannot read image: {image_path}")

    height, width = image.shape[:2]

    detector = cv2.FaceDetectorYN.create(
        str(YUNET_MODEL),
        "",
        (320, 320),
        0.7,
        0.3,
        5000
    )

    detector.setInputSize((width, height))

    _, faces = detector.detect(image)

    if faces is None or len(faces) == 0:
        raise ValueError(f"No face detected in {image_path}")

    if len(faces) > 1:
        raise ValueError(f"Multiple faces detected in {image_path}")

    recognizer = cv2.FaceRecognizerSF.create(
        str(SFACE_MODEL),
        ""
    )

    aligned_face = recognizer.alignCrop(image, faces[0])

    embedding = recognizer.feature(aligned_face)

    return embedding



def compare_faces(embedding1, embedding2):

    # Create SFace recognizer
    recognizer = cv2.FaceRecognizerSF.create(
        str(SFACE_MODEL),
        ""
    )

    # Compare using cosine similarity
    cosine_score = recognizer.match(
        embedding1,
        embedding2,
        cv2.FaceRecognizerSF_FR_COSINE
    )

    # Compare using L2 distance
    l2_distance = recognizer.match(
        embedding1,
        embedding2,
        cv2.FaceRecognizerSF_FR_NORM_L2
    )

    print("\nComparison results:")
    print(f"Cosine similarity: {cosine_score:.4f}")
    print(f"L2 distance: {l2_distance:.4f}")

    if cosine_score >= 0.363:
        print("Initial result: POSSIBLE MATCH")
    else:
        print("Initial result: NO MATCH")



if __name__ == "__main__":

    print("Generating first embedding...")
    embedding1 = generate_embedding(IMAGE_DIR / "yassinphoto.jpeg")

    print("Generating second embedding...")
    embedding2 = generate_embedding(IMAGE_DIR / "yassin2.jpeg")

    print("Comparing faces...")
    compare_faces(embedding1, embedding2)

    print("\nTesting against a different person...")

    embedding3 = generate_embedding(
        IMAGE_DIR / "aliimage.jpeg"
    )

    compare_faces(embedding1, embedding3)
