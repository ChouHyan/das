import pyqtgraph as pg

from utils.logger import get_logger

logger = get_logger("ui.components")

pg.setConfigOptions(antialias=False, useOpenGL=True, enableExperimental=True)
pg.setConfigOption("background", "w")
pg.setConfigOption("foreground", "k")

logger.info("pyqtgraph配置完成")
