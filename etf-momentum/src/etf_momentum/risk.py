"""第一版执行约束：有限、只做多、无杠杆；不增加策略择时条件。"""
import numpy as np


def check_target(target):
    if not np.isfinite(target).all() or (target < 0).any() or target.sum() > 1+1e-10:
        raise ValueError('目标权重必须有限、非负且总和不超过1')


def check_account(cash, shares, nav):
    if not np.isfinite(nav) or nav <= 0 or not np.isfinite(cash) or not np.isfinite(shares).all():
        raise ValueError('净值或账户数值无效')
    if cash < -1e-7 or (shares < -1e-9).any():
        raise ValueError('禁止借款和卖空')
