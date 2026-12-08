class AdviceService:
    def __init__(self, store, send=None, key=None):
        self.store = store

    def generate(self, record):
        raise NotImplementedError
