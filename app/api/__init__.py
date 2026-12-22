from flask import Blueprint, jsonify, render_template

from app.data.provider import AmbiguousPlayerError, DataSourceError, PlayerNotFoundError
from app.spider.nba import LegacySourceError

application = Blueprint("application", __name__)

from . import urls


@application.errorhandler(LegacySourceError)
def handle_legacy_source_error(error):
    return jsonify(code=502, data={}, message="球员数据源暂时不可用，请稍后重试"), 502


@application.errorhandler(AmbiguousPlayerError)
def handle_ambiguous_player(error):
    return jsonify(code=409, data={"candidates": error.candidates}, message=str(error)), 409


@application.errorhandler(PlayerNotFoundError)
def handle_unknown_player(error):
    return jsonify(code=400, data={}, message=str(error)), 400


@application.errorhandler(DataSourceError)
def handle_stats_error(error):
    return jsonify(code=502, data={}, message="官方数据源暂时不可用，请稍后重试"), 502


@application.route("/")
def index():
    return render_template("index.html")
