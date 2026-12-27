"""Register an operator-confirmed local coordinate without any motor command."""
from core import finite


def register_local_reference(printer, config, axes_mm, expected_before):
    if not isinstance(axes_mm,dict) or not axes_mm or set(axes_mm)-set('XYZ'):
        raise ValueError('仅允许登记 X/Y/Z 坐标')
    if len(expected_before)!=3: raise ValueError('请提供登记前 XYZ 坐标')
    before_expected=tuple(finite(value,'登记前坐标') for value in expected_before)
    config.validate(); config.check_position(before_expected)
    target=list(before_expected)
    for axis,value in axes_mm.items(): target['XYZ'.index(axis)]=finite(value,axis)
    config.check_position(target)
    printer.command('M400',10)
    before=tuple(printer.position())
    if any(abs(a-b)>config.tolerance for a,b in zip(before,before_expected)):
        raise ValueError('位置已变化，未登记新坐标')
    command='G92 '+ ' '.join('%s%.4f'%(axis,target['XYZ'.index(axis)]) for axis in 'XYZ' if axis in axes_mm)
    printer.command(command)
    after=tuple(printer.position())
    if any(abs(a-b)>config.tolerance for a,b in zip(after,target)):
        raise RuntimeError('新参考坐标未通过主板回读核实；未发送运动命令')
    return dict(before_logical_mm=before,after_logical_mm=after,command=command,
        motion_command_sent=False,mechanical_home_verified=False)
