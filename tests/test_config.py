import pytest

from fitzones.config import (
    UsageError,
    check_out_is_outside_source,
    load_settings,
)


def test_defaults(tmp_path):
    settings = load_settings(env={}, cwd=tmp_path)
    assert settings.source is None
    assert settings.out == tmp_path / "data"
    assert settings.jobs >= 1


def test_config_file_in_the_current_folder(tmp_path):
    (tmp_path / "fitzones.toml").write_text(
        'source = "fit"\nout = "converted"\njobs = 2\n')
    settings = load_settings(env={}, cwd=tmp_path)
    assert settings.source == tmp_path / "fit"
    assert settings.out == tmp_path / "converted"
    assert settings.jobs == 2


def test_environment_wins_over_the_config_file(tmp_path):
    (tmp_path / "fitzones.toml").write_text('source = "fit"\nout = "a"\n')
    env = {"FITZONES_SOURCE": "/env/fit", "FITZONES_OUT": "/env/out"}
    settings = load_settings(env=env, cwd=tmp_path)
    assert str(settings.source) == "/env/fit"
    assert str(settings.out) == "/env/out"


def test_flags_win_over_everything(tmp_path):
    (tmp_path / "fitzones.toml").write_text('source = "fit"\njobs = 2\n')
    env = {"FITZONES_SOURCE": "/env/fit", "FITZONES_OUT": "/env/out"}
    settings = load_settings(source="/flag/fit", out="/flag/out", jobs=3,
                             env=env, cwd=tmp_path)
    assert str(settings.source) == "/flag/fit"
    assert str(settings.out) == "/flag/out"
    assert settings.jobs == 3


def test_explicit_config_file(tmp_path):
    other = tmp_path / "other.toml"
    other.write_text('out = "elsewhere"\n')
    settings = load_settings(config=str(other), env={}, cwd=tmp_path)
    assert settings.out == tmp_path / "elsewhere"


def test_missing_explicit_config_file_is_a_usage_error(tmp_path):
    with pytest.raises(UsageError):
        load_settings(config=str(tmp_path / "nope.toml"), env={}, cwd=tmp_path)


def test_invalid_config_file_is_a_usage_error(tmp_path):
    (tmp_path / "fitzones.toml").write_text("source = [unclosed\n")
    with pytest.raises(UsageError):
        load_settings(env={}, cwd=tmp_path)


def test_unknown_setting_is_a_usage_error(tmp_path):
    (tmp_path / "fitzones.toml").write_text('sorce = "fit"\n')
    with pytest.raises(UsageError, match="sorce"):
        load_settings(env={}, cwd=tmp_path)


@pytest.mark.parametrize("jobs", [0, -1])
def test_jobs_must_be_positive(tmp_path, jobs):
    with pytest.raises(UsageError):
        load_settings(jobs=jobs, env={}, cwd=tmp_path)


def test_output_must_not_be_the_source_or_inside_it(tmp_path):
    source = tmp_path / "fit"
    source.mkdir()
    with pytest.raises(UsageError):
        check_out_is_outside_source(source, source)
    with pytest.raises(UsageError):
        check_out_is_outside_source(source, source / "data")
    with pytest.raises(UsageError):
        check_out_is_outside_source(source, source / "a" / "b")
    check_out_is_outside_source(source, tmp_path / "data")
    check_out_is_outside_source(source, tmp_path / "fit-data")


def test_output_inside_source_through_a_link_is_refused(tmp_path):
    source = tmp_path / "fit"
    source.mkdir()
    (tmp_path / "link").symlink_to(source)
    with pytest.raises(UsageError):
        check_out_is_outside_source(source, tmp_path / "link" / "data")
