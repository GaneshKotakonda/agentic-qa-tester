
from backend.app.db import (
    build_engine,
    initialize_database,
)


def main():

    # Step 1: Create the PostgreSQL engine
    engine = build_engine()

    try:
        # Step 2: Create missing database tables
        initialize_database(engine)

        print("Database initialized successfully.")

    finally:
        # Step 3: Release database connections
        engine.dispose()


if __name__ == "__main__":
    main()
