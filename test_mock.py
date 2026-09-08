from services.ai_engine import _should_mock
import os

print(f"MOCK_AI env: {os.getenv('MOCK_AI')}")
print(f"GOOGLE_API_KEY env: {os.getenv('GOOGLE_API_KEY')}")
print(f"_should_mock() returns: {_should_mock()}")
