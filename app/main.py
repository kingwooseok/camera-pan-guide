from fastapi import FastAPI


def create_app(data_dir=None):
    return FastAPI(title="Camera Pan Guide")


app = create_app()
