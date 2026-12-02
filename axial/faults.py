class Rejected(ValueError):
    """An input or workflow state the API can explain to the caller."""

    def __init__(self, message, *, status=422, details=None):
        super().__init__(message)
        self.status = status
        self.details = details
