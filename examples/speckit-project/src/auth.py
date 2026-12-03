"""Account lockout."""

MAX_FAILED_ATTEMPTS = 5


class Account:
    def __init__(self):
        self.failed = 0
        self.locked = False

    # @implements 001-user-auth/FR-001
    def fail(self):
        self.failed += 1
        if self.failed >= MAX_FAILED_ATTEMPTS:
            self.locked = True

    # @implements 001-user-auth/FR-002
    def succeed(self):
        if not self.locked:
            self.failed = 0

    def unlock(self):
        self.locked = False
        self.failed = 0
