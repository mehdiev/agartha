"""Pandera contract for the firm-year training frame. A bad frame fails loudly before any model is fit."""

from pandera.pandas import Check, Column, DataFrameSchema

from .ratios import MODEL_FEATURES

training = DataFrameSchema(
    {
        "cik": Column(str),
        "period": Column("datetime64[ns]"),
        "filed": Column("datetime64[ns]"),
        "y": Column(int, Check.isin([0, 1])),
        **{name: Column(float, nullable=True) for name in MODEL_FEATURES},
    },
    strict=False,
    coerce=False,
)


def check_training(frame):
    return training.validate(frame)
