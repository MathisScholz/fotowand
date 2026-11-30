import numpy as np
import pytest

from fotowand.config import FilterConfig
from fotowand.filter.faces import Face
from fotowand.filter.judge import Analysis, analyse, judge
from fotowand.filter.metrics import Exposure

CFG = FilterConfig()
GOOD = Exposure(mean=120, dark=0.0, bright=0.0)


def face(blink=0.0, smile=0.5, box=(0, 0, 100, 100)):
    return Face(box, blink, smile)


def analysis(sharp=200.0, exp=GOOD, faces=()):
    return Analysis(sharp, exp, tuple(faces), tuple(faces))


def test_good_photo_without_face_is_accepted():
    verdict = judge(analysis(), CFG)
    assert verdict.accepted and verdict.score >= 90 and verdict.reasons == ()


def test_blurry_photo_is_rejected():
    assert "Unscharf" in judge(analysis(sharp=10), CFG).reasons


def test_closed_eyes_name_the_person():
    verdict = judge(analysis(faces=[face(), face(blink=0.9)]), CFG)
    assert verdict.reasons == ("Augen zu (Person 2)",)
    assert not verdict.accepted


def test_allowed_share_of_closed_eyes():
    cfg = FilterConfig(max_anteil_augen_zu=0.5)
    assert judge(analysis(faces=[face(), face(blink=0.9)]), cfg).accepted
    two_closed = judge(analysis(faces=[face(blink=0.9), face(blink=0.9), face()]), cfg)
    assert two_closed.reasons == ("Augen zu (Person 1)", "Augen zu (Person 2)")


def test_faces_without_values_do_not_fail_or_count():
    unknown = judge(analysis(faces=[face(None, None), face(None, None)]), CFG)
    assert unknown.accepted and unknown.score >= 80


@pytest.mark.parametrize("exp,reason", [
    (Exposure(10, 0.9, 0.0), "Unterbelichtet"),
    (Exposure(250, 0.0, 0.9), "Überbelichtet"),
])
def test_bad_exposure(exp, reason):
    assert reason in judge(analysis(exp=exp), CFG).reasons


def test_minimum_score_is_only_named_without_other_reason():
    cfg = FilterConfig(min_punktzahl=101)
    assert judge(analysis(), cfg).reasons == ("Punktzahl unter Mindestwert",)
    assert judge(analysis(sharp=10), cfg).reasons == ("Unscharf",)


def test_smiling_scores_higher():
    assert judge(analysis(faces=[face(smile=0.9)]), CFG).score > judge(analysis(faces=[face(smile=0.0)]), CFG).score


def test_all_weights_zero_does_not_crash():
    cfg = FilterConfig(gewicht_schaerfe=0, gewicht_augen=0, gewicht_laecheln=0,
                       gewicht_gesichter=0, gewicht_belichtung=0, min_punktzahl=0)
    assert judge(analysis(), cfg).score == 0


def test_zero_limits_do_not_crash():
    cfg = FilterConfig(min_schaerfe=0, max_anteil_dunkel=0, max_anteil_hell=0)
    assert judge(analysis(), cfg).accepted


def test_tiny_face_is_not_relevant():
    image = np.full((1000, 2000, 3), 120, np.uint8)
    big, tiny = face(box=(100, 100, 200, 200)), face(box=(900, 100, 20, 20))
    result = analyse(image, [big, tiny], CFG)
    assert result.faces == (big, tiny)
    assert result.relevant == (big,)


def test_exposure_is_measured_on_faces():
    image = np.zeros((500, 500, 3), np.uint8)
    image[100:300, 100:300] = 150
    result = analyse(image, [face(box=(100, 100, 200, 200))], CFG)
    assert result.exposure.dark < 0.1
    assert analyse(image, [], CFG).exposure.dark > 0.8


def test_sharpest_relevant_face_counts():
    image = np.full((400, 800, 3), 120, np.uint8)
    image[100:300:4, 500:700] = 250
    flat, detailed = face(box=(100, 100, 200, 200)), face(box=(500, 100, 200, 200))
    assert analyse(image, [flat, detailed], CFG).sharpness > CFG.min_schaerfe
    assert analyse(image, [flat], CFG).sharpness == 0.0


def test_very_dim_photo_is_underexposed_even_without_pure_black():
    dim = Exposure(mean=10, dark=0.1, bright=0.0)
    assert judge(analysis(exp=dim), CFG).reasons == ("Unterbelichtet",)
    assert judge(analysis(exp=dim), FilterConfig(min_helligkeit=0)).accepted


def test_normal_darker_face_is_not_underexposed():
    assert judge(analysis(exp=Exposure(mean=60, dark=0.05, bright=0.0)), CFG).accepted


def test_faces_have_their_own_sharpness_limit():
    assert judge(analysis(sharp=25, faces=[face()]), CFG).accepted
    assert "Unscharf" in judge(analysis(sharp=25), CFG).reasons
    assert "Unscharf" in judge(analysis(sharp=10, faces=[face()]), CFG).reasons
    strict = FilterConfig(min_schaerfe_gesicht=30)
    assert "Unscharf" in judge(analysis(sharp=25, faces=[face()]), strict).reasons


def test_score_uses_the_limit_that_applies():
    soft = analysis(sharp=30, faces=[face()])
    assert judge(soft, CFG).score > judge(soft, FilterConfig(min_schaerfe_gesicht=60)).score
