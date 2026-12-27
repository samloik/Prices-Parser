# from selenium import webdriver
import os
import platform
import re
import subprocess
import sys

from loguru import logger
from ParserAbstract.Response import Response

import undetected_chromedriver as uc  # pip install undetected-chromedriver

from time import sleep

class SeleniumWebDriver:
    CURRENT_SYSTEM = "windows"
    # CURRENT_SYSTEM = "linux"

    # Chrome может быть установлен без root в домашний каталог (см. scripts/install-chrome.sh).
    CHROME_BINARY_CANDIDATES = (
        os.environ.get("CHROME_BINARY", ""),
        os.path.expanduser("~/.local/opt/chrome/opt/google/chrome/google-chrome"),
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
    )


    def __init__(self, time_to_read_first_page=10, time_to_read_next_page=5):
        self.driver, self.options = self.anonymize_web_driver()
        self.TIME_TO_READ_FIRST_PAGE = time_to_read_first_page    # задержка (секунд) для прогрузки первой стариницы
        self.TIME_TO_READ_NEXT_PAGE = time_to_read_next_page      # задержка (секунд) после запроса страницы
        self.is_first_page_to_load = True


    @classmethod
    def find_chrome_binary(cls):
        for path in cls.CHROME_BINARY_CANDIDATES:
            if path and os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None

    @staticmethod
    def get_chrome_major_version(binary):
        try:
            out = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=30).stdout
            match = re.search(r"(\d+)\.", out)
            if match:
                return int(match.group(1))
        except Exception as err:
            logger.warning(f'Не удалось определить версию Chrome [{binary}]: {err}')
        return None

    # @staticmethod
    def anonymize_web_driver(self):

        platform = sys.platform
        if platform.endswith("linux"):
            self.CURRENT_SYSTEM = "linux"

        options = uc.ChromeOptions()
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--window-size=1440,900")
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_argument(f"--user-data-dir={os.path.expanduser('~/.cache/prices-parser-chrome')}")

        binary = self.find_chrome_binary()
        version_main = None
        if binary:
            options.binary_location = binary
            version_main = self.get_chrome_major_version(binary)
            logger.info(f'Используем Chrome [{binary}] версия [{version_main}]')

        # Без явного version_main undetected_chromedriver подберёт chromedriver под браузер.
        driver = uc.Chrome(options=options, version_main=version_main)

        try:
            browser_version = driver.capabilities['browserVersion']
            driver_version = driver.capabilities['chrome']['chromedriverVersion'].split(' ')[0]
            logger.info( f'[Платформа: {self.CURRENT_SYSTEM}] [{browser_version=}] [{driver_version=}]')
        except Exception as Err:
            logger.error('Ошибка при определении версий браузера и хромдрайвера')

        # driver.get("https://proxy6.net/privacy")
        # driver.get("https://habarovsk.leroymerlin.ru/catalogue/suhie-smesi-i-gruntovki/?page=2")
        # sleep(100)
        # exit(0)
        try:
            driver.maximize_window()
        except Exception as err:
            logger.warning(f'Не удалось развернуть окно браузера (размер задан опцией --window-size): {err}')

        # https://piprogramming.org/articles/How-to-make-Selenium-undetectable-and-stealth--7-Ways-to-hide-your-Bot-Automation-from-Detection-0000000017.html

        return driver, options

    #
    # def anonymizeWebDriver2(self):
    #
    # https://piprogramming.org/articles/How-to-make-Selenium-undetectable-and-stealth--7-Ways-to-hide-your-Bot-Automation-from-Detection-0000000017.html
    #
    #     DRIVER_LOCATION, BINARY_LOCATION = self.getDriverLocation()
    #
    #     service = Service(DRIVER_LOCATION)
    #     # service = Service(Service(ChromeDriverManager().install())) - не работает
    #
    #     options = webdriver.ChromeOptions()
    #
    #     if BINARY_LOCATION:
    #         options.binary_location = BINARY_LOCATION
    #
    #         # options.add_argument('--disable-gpu')  # Only included in Linux version
    #         # options.add_argument('--no-sandbox')  # Only included in Linux version
    #
    #     # options.add_argument('--headless')    # - C headless не работает
    #     options.add_argument('--disable-blink-features=AutomationControlled')  # первое !!!
    #
    #     #
    #     # options.add_experimental_option('excludeSwitches', ['enable-automation'])   # дополнительно
    #     # options.add_experimental_option('useAutomationExtension', False)            # дополнительно
    #     #
    #
    #     driver = webdriver.Chrome(service=service, options=options)
    #     # driver = webdriver.Chrome(options=options)
    #
    #     driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {  # второе !!!
    #         'source': '''
    #             delete window.cdc_adoQpoasnfa76pfcZLmcfl_Array;
    #             delete window.cdc_adoQpoasnfa76pfcZLmcfl_Promise;
    #             delete window.cdc_adoQpoasnfa76pfcZLmcfl_Symbol;
    #         '''
    #     })
    #
    #     driver.maximize_window()
    #
    #     return driver, options


    # def get_driver_location(self):
    #     current_os = platform.system()
    #     if current_os == "Windows":
    #         DRIVER_LOCATION = 'C:\PycharmProjects\Price-monitoring-project\chromedriver.exe'
    #         BINARY_LOCATION = None
    #     else: # Linux
    #         DRIVER_LOCATION = '/usr/bin/chromedriver'
    #         BINARY_LOCATION = '/usr/bin/google-chrome-stable'
    #     return DRIVER_LOCATION, BINARY_LOCATION


    def get_html_page(self, url):
        html = ""
        TIME_TO_WAIT_AFTER_ERROR = 120  # время ожидания после ошибки 120 секунд
        NUMBER_OF_ATTEMPTS = 3          # количество попыток прочитать страницу

        for number_of_attempts in range(1, NUMBER_OF_ATTEMPTS+1):
            try:
                self.driver.get(url)
                if self.is_first_page_to_load:
                    self.is_first_page_to_load = False
                    logger.info(f'Ждем загрузки первой страницы [{self.TIME_TO_READ_FIRST_PAGE}] секунд [{url}]')
                    sleep(self.TIME_TO_READ_FIRST_PAGE)
                else:
                    logger.info(f'Ждем загрузки следующей страницы [{self.TIME_TO_READ_NEXT_PAGE}] секунд [{url}]')
                    sleep(self.TIME_TO_READ_NEXT_PAGE)   # TODO отрегулировать параметр времени
                html = self.driver.page_source
                response = Response("200", html, None)
                return response
            except Exception as Err:
                logger.error(f'Ошибка [{Err}]')
                logger.info(f'Попытка [{number_of_attempts} из {NUMBER_OF_ATTEMPTS}] запроса страницы не удалась')
                # logger.info(f'Ошибка [{str(Err)}]')
                if number_of_attempts < NUMBER_OF_ATTEMPTS:
                    logger.info(f'Спим [{TIME_TO_WAIT_AFTER_ERROR}] секунд')
                    sleep(TIME_TO_WAIT_AFTER_ERROR)

        # response = Response("BAD", None, str(Err))
        # return response

        error_msg = "Все попытки получить страницу иcчерпаны - страница не получена"
        response = Response("BAD", None, error_msg)
        return response

    def __del__(self):
        # убираем сообщение об ошибке так:
        #     time.sleep(0.1)
        # OSError: [WinError 6] Неверный дескриптор
        # https://github.com/ultrafunkamsterdam/undetected-chromedriver/issues/955
        try:
            self.driver.close()
            sleep(0.1)
            # self.driver.quit()
            # sleep(1)
        except Exception as Err:
            pass



def test():
    # logger.add("loger.log", backtrace=True, diagnose=True, level='INFO', rotation="2 day" )

    web = SeleniumWebDriver(0,0)

    res = web.get_html_page('https://google.com')
    print(res.html[:1000])

    sleep(5)

if __name__ == '__main__':
    test()
