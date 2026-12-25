FROM python:3.13-slim
COPY recorder.py /recorder.py
CMD ["python3", "-u", "/recorder.py"]
