"""pytest 公共夹具：每个测试使用独立临时 SQLite 与 Flask 测试客户端。"""

import pytest

from astro.web import create_app


@pytest.fixture()
def app(tmp_path):
    application = create_app(db_path=str(tmp_path / "test_astro.db"))
    application.config["TESTING"] = True
    yield application


@pytest.fixture()
def client(app):
    return app.test_client()
