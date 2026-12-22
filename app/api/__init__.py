from flask import Blueprint, jsonify, render_template

from app.spider.nba import LegacySourceError

application = Blueprint("application", __name__)

from . import urls


@application.errorhandler(LegacySourceError)
def handle_legacy_source_error(error):
    return jsonify(code=502, data={}, message="球员数据源暂时不可用，请稍后重试"), 502


@application.route("/")
def index():
    return render_template("index.html")
