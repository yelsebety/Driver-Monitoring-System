
from backend.app.database import SessionLocal
from backend.app.models import Driver


db = SessionLocal()

try:
    test_driver = Driver(
        full_name="Temporary ORM Test",
        email="orm_test@example.com"
    )

    db.add(test_driver)
    db.flush()

    print("Driver inserted successfully!")
    print("Generated ID:", test_driver.driver_id)

    db.rollback()
    print("Transaction rolled back successfully!")

except Exception as e:
    db.rollback()
    print("Test failed:", e)

finally:
    db.close()
