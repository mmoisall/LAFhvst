"""core.kde 단위 테스트 — 업로드 확률/스케줄 학습 순수 함수."""

from datetime import datetime

import pytest

from core import kde


def test_parse_history_list_and_json():
    entries = [{"day": 1, "hour": 9.5}, {"day": 6, "hour": 23}]
    assert kde.parse_history(entries) == [{"day": 1, "hour": 9.5}, {"day": 6, "hour": 23.0}]
    assert kde.parse_history(kde.dump_history(entries)) == [
        {"day": 1, "hour": 9.5},
        {"day": 6, "hour": 23.0},
    ]


def test_parse_history_invalid_inputs():
    assert kde.parse_history(None) == []
    assert kde.parse_history("") == []
    assert kde.parse_history("not json") == []
    assert kde.parse_history(12345) == []
    assert kde.parse_history([{"day": "x"}, "junk", None]) == []


def test_parse_history_wraps_day_and_hour():
    assert kde.parse_history([{"day": 8, "hour": 25.5}]) == [{"day": 1, "hour": 1.5}]
    assert kde.parse_history([{"day": -1, "hour": -1.0}]) == [{"day": 6, "hour": 23.0}]


def test_history_points_and_weektime():
    points = kde.history_points([{"day": 2, "hour": 6}])
    assert points == [54.0]
    assert kde.weektime(0, 0) == 0.0
    assert kde.weektime(3, 12) == 84.0


def test_density_at_empty_and_peak():
    assert kde.density_at([], 10.0) == 0.0
    points = kde.history_points([{"day": 0, "hour": 12}])
    at_peak = kde.density_at(points, 12.0)
    away = kde.density_at(points, 0.0)
    assert at_peak > 0
    assert at_peak > away


def test_density_at_circular_wraparound():
    # 원형 KDE: x=167(일 23시) 과 x=168≡0(월 0시) 은 서로 이웃 — 월 0시 피크가
    # 주 경계를 넘어 일 23시에도 밀도를 남겨야 한다
    points = kde.history_points([{"day": 0, "hour": 0}])
    assert kde.density_at(points, 167.0) > kde.density_at(points, 84.0)
    # 랩어라운드 대칭: 피크(0h) 기준 x=1 과 x=167 은 같은 거리
    assert abs(kde.density_at(points, 167.0) - kde.density_at(points, 1.0)) < 1e-6


def test_max_density_nonempty():
    points = kde.history_points([{"day": 1, "hour": 9}])
    assert kde.max_density(points) > 0
    assert kde.max_density([]) == 0.0


def test_peak_density_matches_grid_and_is_reused():
    """최대 밀도는 그리드 값과 같고, 같은 이력이면 다시 계산하지 않는다."""
    points = kde.history_points([{"day": 1, "hour": 9}, {"day": 4, "hour": 21}])
    expected = kde.max_density(points, step=1.0)
    kde._peak_cache.cache_clear()
    assert kde.peak_density(points) == pytest.approx(expected)
    assert kde.peak_density(list(points)) == pytest.approx(expected)
    hits = kde._peak_cache.cache_info().hits
    assert hits >= 1, "같은 이력인데 캐시를 쓰지 않았다"
    assert kde.peak_density([]) == 0.0


def test_upcoming_mean_density_prefers_near_peak():
    points = kde.history_points([{"day": 0, "hour": 12}])
    near = kde.upcoming_mean_density(points, start_weektime=11.5, window_hours=1.0)
    far = kde.upcoming_mean_density(points, start_weektime=0.0, window_hours=1.0)
    assert near > far
    assert kde.upcoming_mean_density([], 0.0, 1.0) == 0.0


def test_weight_from_density_bounds():
    assert kde.weight_from_density(0.0) == kde.WEIGHT_MAX
    assert kde.weight_from_density(1.0) == kde.WEIGHT_MIN
    assert kde.weight_from_density(0.5) == pytest.approx(1.25)
    # 범위 밖 입력은 클램프
    assert kde.weight_from_density(-3.0) == kde.WEIGHT_MAX
    assert kde.weight_from_density(9.0) == kde.WEIGHT_MIN


def test_next_wait_minutes_clamps_and_direction():
    busy = kde.next_wait_minutes(60, 1.0)
    idle = kde.next_wait_minutes(60, 0.0)
    assert busy < idle
    assert busy >= kde.MIN_WAIT_MINUTES
    # base 주기 클램프(10~1440분)
    tiny = kde.next_wait_minutes(0, 0.5)
    huge = kde.next_wait_minutes(999999, 0.5)
    assert tiny >= kde.MIN_BASE_CYCLE_MINUTES * kde.WEIGHT_MIN * 0.5
    assert huge <= kde.MAX_WAIT_MINUTES


def test_update_cycle_ema_shrink_and_grow():
    assert kde.update_cycle_ema(100, True) < 100
    assert kde.update_cycle_ema(100, False) > 100
    # 기본값(60) 기준 동작
    assert kde.update_cycle_ema(None, True) == int(round(60 * kde.CYCLE_SHRINK))
    assert kde.update_cycle_ema(0, False) == int(round(60 * kde.CYCLE_GROW))
    # 경계 클램프
    assert kde.update_cycle_ema(kde.MAX_BASE_CYCLE_MINUTES, False) == kde.MAX_BASE_CYCLE_MINUTES
    assert kde.update_cycle_ema(kde.MIN_BASE_CYCLE_MINUTES, True) == kde.MIN_BASE_CYCLE_MINUTES


def test_state_label_thresholds():
    assert kde.state_label(0.7, 30).startswith("집중 관찰 중")
    assert kde.state_label(0.1, 30).startswith("휴면기")
    assert kde.state_label(0.4, 30).startswith("관찰 중")
    assert "분" in kde.state_label(0.4, 30)
    assert "시간" in kde.state_label(0.4, 120)


def test_predict_empty_history_neutral():
    now = datetime(2026, 11, 30, 10, 0, 0)  # 월요일
    result = kde.predict([], 60, now)
    assert result["history_count"] == 0
    assert result["relative_density"] == 0.5
    assert result["base_cycle"] == 60
    assert kde.MIN_WAIT_MINUTES <= result["next_wait"] <= kde.MAX_WAIT_MINUTES


def test_predict_busy_now_shorter_wait_than_dormant():
    now = datetime(2026, 11, 30, 10, 0, 0)  # 월요일 10시
    busy_history = [{"day": 0, "hour": 10}] * 10
    dormant_history = [{"day": 3, "hour": 4}] * 10
    busy = kde.predict(busy_history, 60, now)
    dormant = kde.predict(dormant_history, 60, now)
    assert busy["relative_density"] > dormant["relative_density"]
    assert busy["next_wait"] < dormant["next_wait"]
    assert busy["label"].startswith("집중 관찰 중")
    assert dormant["label"].startswith("휴면기")


def test_density_grid_shape_and_bounds():
    grid = kde.density_grid([{"day": 0, "hour": 12}])
    assert len(grid) == 7
    assert all(len(row) == 24 for row in grid)
    assert all(0.0 <= v <= 1.0 for row in grid for v in row)
    # 피크 근처(월 12시)가 원점(월 0시)보다 밀도 높음
    assert grid[0][12] > grid[0][0]


def test_density_grid_empty_all_zero():
    grid = kde.density_grid([])
    assert len(grid) == 7
    assert all(v == 0.0 for row in grid for v in row)
