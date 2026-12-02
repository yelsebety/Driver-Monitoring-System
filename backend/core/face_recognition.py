
"""Driver face recognition using OpenCV YuNet and SFace.

Responsibilities:
- Detect faces using YuNet.
- Generate 128-dimensional SFace embeddings.
- Compare live embeddings against registered driver embeddings.
- Support multiple embeddings per driver.
- Return the best driver match and similarity score.

This module does not communicate with the API or modify the
existing MediaPipe behavior-detection pipeline.
"""

from pathlib import Path

import cv2
import numpy as np


class FaceRecognizer:
    def __init__(
        self,
        yunet_model="models/face_detection_yunet_2023mar.onnx",
        sface_model="models/face_recognition_sface_2021dec.onnx",
        threshold=0.55,
    ):
        self.yunet_model = Path(yunet_model)
        self.sface_model = Path(sface_model)
        self.threshold = threshold

        self.detector = None
        self.recognizer = None

        # Each item contains:
        # {"driver_id": ..., "embedding": numpy array}
        self.database_embeddings = []

        self.load_models()

    def load_models(self):
        """Load YuNet and SFace models once."""

        if not self.yunet_model.exists():
            raise FileNotFoundError(
                f"YuNet model not found: {self.yunet_model}"
            )

        if not self.sface_model.exists():
            raise FileNotFoundError(
                f"SFace model not found: {self.sface_model}"
            )

        self.detector = cv2.FaceDetectorYN.create(
            str(self.yunet_model),
            "",
            (320, 320),
            0.6,
            0.3,
            5000,
        )

        self.recognizer = cv2.FaceRecognizerSF.create(
            str(self.sface_model),
            "",
        )

        print("[FaceRecognizer] YuNet and SFace loaded successfully.")

    def get_embedding(self, frame):
        """
        Detect the most confident face and generate its SFace embedding.

        Returns:
            numpy array of shape (128,), or None if no face is detected.
        """

        if frame is None or frame.size == 0:
            return None

        height, width = frame.shape[:2]

        self.detector.setInputSize((width, height))

        _, faces = self.detector.detect(frame)

        if faces is None or len(faces) == 0:
            return None

        # Select the most confident detected face.
        face = max(faces, key=lambda item: item[-1])

        aligned_face = self.recognizer.alignCrop(frame, face)

        embedding = self.recognizer.feature(aligned_face)

        return embedding.flatten().astype(np.float32)

    def load_database_embeddings(self, records):
        """
        Load active driver embeddings returned by the API.
        """

        prepared_embeddings = []

        for record in records:
            driver_id = record.get("driver_id")
            embedding = record.get("embedding")

            if not driver_id or embedding is None:
                continue

            vector = np.asarray(
                embedding,
                dtype=np.float32
            ).flatten()

            if vector.shape != (128,):
                continue

            if not np.all(np.isfinite(vector)):
                continue

            prepared_embeddings.append(
                {
                    "driver_id": driver_id,
                    "embedding": vector,
                }
            )

        self.database_embeddings = prepared_embeddings

        print(
            f"[FaceRecognizer] Loaded "
            f"{len(self.database_embeddings)} active embeddings."
        )

    def recognize(self, frame):
        """
        Recognize the face in a camera frame.

        Returns:
            {
                "driver_id": str or None,
                "score": float or None,
                "recognized": bool
            }
        """

        if not self.database_embeddings:
            print("[IDENTITY] No registered drivers available.")
            return {
                "driver_id": None,
                "score": None,
                "recognized": False,
            }

        live_embedding = self.get_embedding(frame)

        if live_embedding is None:
            print("[IDENTITY] No face detected.")
            return {
                "driver_id": None,
                "score": None,
                "recognized": False,
            }

        best_scores = {}

        for record in self.database_embeddings:
            driver_id = record["driver_id"]
            stored_embedding = record["embedding"]

            score = float(
                self.recognizer.match(
                    live_embedding.reshape(1, -1),
                    stored_embedding.reshape(1, -1),
                    cv2.FaceRecognizerSF_FR_COSINE,
                )
            )

            # Keep the highest score among all embeddings
            # belonging to the same driver.
            if (
                driver_id not in best_scores
                or score > best_scores[driver_id]
            ):
                best_scores[driver_id] = score

        if not best_scores:
            print("[IDENTITY] No valid embeddings available.")
            return {
                "driver_id": None,
                "score": None,
                "recognized": False,
            }

        best_driver_id = max(
            best_scores,
            key=best_scores.get,
        )

        best_score = best_scores[best_driver_id]
        similarity_percentage = best_score * 100

        if best_score >= self.threshold:
            print(
                f"[IDENTITY] Similarity: "
                f"{similarity_percentage:.2f}% "
                f"| Status: RECOGNIZED "
                f"| Driver: {best_driver_id}"
            )

            return {
                "driver_id": best_driver_id,
                "score": best_score,
                "recognized": True,
            }

        print(
            f"[IDENTITY] Similarity: "
            f"{similarity_percentage:.2f}% "
            f"| Status: UNKNOWN "
            f"| Threshold: {self.threshold * 100:.2f}%"
        )

        return {
            "driver_id": None,
            "score": best_score,
            "recognized": False,
        }
