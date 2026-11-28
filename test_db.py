from sqlalchemy import text
from backend.app.database import engine


def test_connection():
    with engine.connect() as connection:
        result = connection.execute(
            text("SELECT current_database(), current_user;")
        )

        row = result.fetchone()

        print("Successfully connected to Neon!")
        print("Database:", row[0])
        print("User:", row[1])


if __name__ == "__main__":
    test_connection()