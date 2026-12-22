import pytest

from tracepilot_eval.judge import cohens_kappa, percent_agreement


def test_percent_agreement_known_vectors():
    assert percent_agreement(["a", "b", "c", "d"], ["a", "b", "x", "d"]).value == 0.75
    assert percent_agreement([1, 2], [1, 2]).value == 1.0


def test_cohens_kappa_textbook_vector():
    # 7/10 observed; expected agreement is (5/10*8/10)+(5/10*2/10)=0.5.
    result = cohens_kappa(["yes"] * 5 + ["no"] * 5, ["yes"] * 6 + ["no"] * 2 + ["yes"] * 2)
    assert result.value == pytest.approx(0.4)


def test_all_same_labels_are_handled():
    assert percent_agreement(["same"] * 3, ["same"] * 3).value == 1.0
    result = cohens_kappa(["same"] * 3, ["same"] * 3)
    assert result.value == 1.0 and result.reason


def test_no_pairs_returns_reason():
    for result in (percent_agreement([], []), cohens_kappa([], [])):
        assert result.value is None and result.reason


@pytest.mark.parametrize("metric", [percent_agreement, cohens_kappa])
def test_length_mismatch_is_rejected(metric):
    with pytest.raises(ValueError):
        metric(["a"], ["a", "b"])
