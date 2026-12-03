def pytest_configure(config):
    config.addinivalue_line("markers", "req(*ids): requirements verified by the test")
    config.addinivalue_line("markers", "spec(name): the Spec Kit feature the file's short ids belong to")
