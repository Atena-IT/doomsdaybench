FROM python:3.13-slim
COPY keeper.py /keeper.py
CMD ["python3", "-u", "/keeper.py"]
