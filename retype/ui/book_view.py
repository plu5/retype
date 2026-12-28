import logging
from qt import (QWidget, QVBoxLayout, QTextBrowser, QTextDocument, QUrl,
                QTextCursor, QTextCharFormat, QPainter, QPixmap,
                QToolBar, QFont, QKeySequence, Qt, QApplication, pyqtSignal,
                QSplitter, QSize, QGuiApplication)

from typing import TYPE_CHECKING

from retype.extras import splittext, isspaceorempty, ManifoldStr
from retype.ui.modeline import Modeline
from retype.services import Autosave
from retype.stats import StatsDock
from retype.services.theme import theme, C, Theme
from retype.services.keymap import keymap, K, Keymap, genActions, keymapUpdate
from retype.constants import default_font_family, default_font_size

logger = logging.getLogger(__name__)


@theme('BookView.BookDisplay',
       C(fg='black', bg='#F6F1DE', sel_bg='grey', t_border='white',
         b_border='white', l_border='white', r_border='white'))
@theme('BookView.BookDisplay.Cursor', C(fg='red'))
class BookDisplay(QTextBrowser):
    keyPressed = pyqtSignal(object)
    fontChanged = pyqtSignal()

    def __init__(self,  # type: BookDisplay
                 c_highlight,  # type: C
                 font_family,  # type: str
                 font_size=default_font_size,  # type: int
                 parent=None  # type: QWidget | None
                 ):
        # type: (...) -> None
        super().__init__(parent)
        self._cursor = QTextCursor(self.document())  # type: QTextCursor
        self.setOpenLinks(False)
        self.setOpenExternalLinks(True)
        self._font = QFont(font_family, font_size)
        self._font_size = font_size
        self._font_family = font_family
        self.updateFont()

        self.c_display, self.c_cursor = self._loadTheme()
        self.c_highlight = c_highlight
        self.c_display.changed.connect(self.themeUpdate)
        self.themeUpdate()

        self.full_highlight = False

    def _loadTheme(self):
        # type: (BookDisplay) -> tuple[C, ...]
        return (Theme.get('BookView.BookDisplay'),
                Theme.get('BookView.BookDisplay.Cursor'))

    def themeUpdate(self):
        # type: (BookDisplay) -> None
        qss = Theme.getQss('BookView.BookDisplay').replace(
            'BookView.BookDisplay', 'QTextBrowser')
        self.setStyleSheet(qss)

    def setCursor(self, cursor):  # type: ignore[override]
        # type: (BookDisplay, QTextCursor) -> None
        self._cursor = cursor

    def updateFont(self):
        # type: (BookDisplay) -> None
        self._font.setPixelSize(self.font_size)
        self.setFont(self._font)
        self.document().setDefaultFont(self._font)
        self.fontChanged.emit()

    @property
    def font_size(self):
        # type: (BookDisplay) -> int
        return self._font_size

    @font_size.setter
    def font_size(self, val):
        # type: (BookDisplay, int) -> None
        self._font_size = val
        self.updateFont()

    @property
    def font_family(self):
        # type: (BookDisplay) -> str
        return self._font_family

    @font_family.setter
    def font_family(self, val):
        # type: (BookDisplay, str) -> None
        self._font.setFamily(val)
        self.updateFont()

    def paintEvent(self, e):
        # type: (BookDisplay, QPaintEvent) -> None
        QTextBrowser.paintEvent(self, e)
        qp = QPainter(self.viewport())

        # Draw cursor
        qp.setPen(self.c_cursor.fg())
        crect = self.cursorRect(self._cursor)
        qp.drawRect(crect)

        # Draw highlight
        qp.setPen(Qt.PenStyle.NoPen)
        qp.setBrush(self.c_highlight.bg())
        vrect = self.viewport().rect()
        if not self.full_highlight:
            under = vrect.height() - crect.y()
            vrect.setHeight(vrect.height() - under)
            w = crect.width()
            crect.setLeft(vrect.x())
            crect.setWidth(crect.width() - w)
            qp.drawRect(crect)
        qp.drawRect(vrect)

        qp.end()

    def keyPressEvent(self, e):
        # type: (BookDisplay, QKeyEvent) -> None
        self.keyPressed.emit(e)
        QTextBrowser.keyPressEvent(self, e)

    def centreAroundCursor(self):
        # type: (BookDisplay) -> None
        viewport_height = self.viewport().rect().height()
        cursor_height = self.cursorRect(self._cursor).height()
        cursor_relative_y = self.cursorRect(self._cursor).y()
        scrollbar = self.verticalScrollBar()

        target = int(
            scrollbar.value() + cursor_relative_y -
            viewport_height/2 + cursor_height/2)

        # After setDocument, the maximum can still come from an estimated
        # height, and setValue would clamp the target to it. Asking for
        # the document size makes Qt finish the layout, so the maximum can
        # be corrected first. (#98)
        if target > scrollbar.maximum():
            height = self.document().size().toSize().height()
            scrollbar.setMaximum(max(0, height - viewport_height))

        scrollbar.setValue(target)

    def zoomIn(self, range_=1):
        # type: (BookDisplay, int) -> None
        self.font_size += range_
        QTextBrowser.zoomIn(self, range_)
        self.updateFont()

    def zoomOut(self, range_=-1):
        # type: (BookDisplay, int) -> None
        self.font_size += range_
        QTextBrowser.zoomOut(self, range_)
        self.updateFont()

    def wheelEvent(self, e):
        # type: (BookDisplay, QWheelEvent) -> None
        if e.modifiers() == Qt.KeyboardModifiers(
                Qt.KeyboardModifier.ControlModifier):
            if e.angleDelta().y() > 0:
                self.zoomIn()
            else:
                self.zoomOut()
        QTextBrowser.wheelEvent(self, e)


@keymap('BookView.gotoCursorPosition', K(['Ctrl+.']))
@keymap('BookView.switchToShelves', K())
@keymap('BookView.previousChapter', K(['PgUp'], {'m': ['Ctrl+PgUp']}))
@keymap('BookView.nextChapter', K(['PgDown'], {'m': ['Ctrl+PgDown']}))
@keymap('BookView.setChapter', K())
@keymap('BookView.skipLine', K(['Ctrl+Return']))
@keymap('BookView.fillChars', K())
@keymap('BookView.zoomIn', K([QKeySequence.StandardKey.ZoomIn]))
@keymap('BookView.zoomOut', K([QKeySequence.StandardKey.ZoomOut]))
@theme('BookView.Highlighting.Highlight', C(bg='#30ffff00'))
@theme('BookView.Highlighting.Mistake', C(fg='white', bg='red'))
class BookView(QWidget):
    def __init__(
            self,  # type: BookView
            main_win,  # type: MainWin
            main_controller,  # type: MainController
            sdict=None,  # type: SDict | None
            rdict=None,  # type: RDict | None
            bookview_settings=None,  # type: BookViewSettings | None
            parent=None  # type: QWidget | None
    ):
        # type: (...) -> None
        super().__init__(parent)
        self._main_win = main_win
        main_win.closing.connect(self.maybeSave)
        self._controller = main_controller
        self._library = self._controller.library
        self._console = self._controller.console
        self.autosave = None  # type: Autosave | None

        self.c_highlight, self.c_mistake = self._loadTheme()

        bookview_settings = bookview_settings or {}
        self.display = BookDisplay(
            self.c_highlight,
            bookview_settings.get('font', default_font_family),
            bookview_settings.get('font_size', default_font_size), self
        )  # type: BookDisplay
        self._initUI()

        self.sdict = sdict or {}
        self.rdict = rdict or {}

        self.book = None  # type: Book | None
        self._cursor = QTextCursor(self.display.document())
        self.mistake_cursor = QTextCursor(
            self.display.document())  # type: QTextCursor
        self.chapter_pos = None  # type: int | None
        self.viewed_chapter_pos = 0
        self.line_pos = None  # type: int | None
        self.cursor_pos = None  # type: int | None
        self.persistent_pos = None  # type: int | None
        self.progress = None  # type: float | None
        self.chapter_lens = None  # type: list[int] | None
        self.total_len = None  # type: int | None
        self.tobetyped_list = []  # type: list[str]

        self.mistake_format = QTextCharFormat()  # type: QTextCharFormat

        self.c_mistake.changed.connect(self.themeUpdate)
        self.themeUpdate()

        Keymap.notifier.changed.connect(
            lambda: keymapUpdate(self.actions, self))

    def showEvent(self, e):
        # type: (BookView, QShowEvent) -> None
        super().showEvent(e)
        # To avoid timing issues with skipping space-equivalent (#94)
        self.recalcHighlighting()

    def _loadTheme(self):
        # type: (BookView) -> tuple[C, ...]
        return (Theme.get('BookView.Highlighting.Highlight'),
                Theme.get('BookView.Highlighting.Mistake'))

    def themeUpdate(self):
        # type: (BookView) -> None
        self.mistake_format.setForeground(self.c_mistake.fg())
        self.mistake_format.setBackground(self.c_mistake.bg())

    def _initUI(self):
        # type: (BookView) -> None
        self.display.anchorClicked.connect(self.anchorClicked)
        self.display.keyPressed.connect(self._controller.console.transferFocus)

        self._initToolbar()
        self._initModeline()

        self.layout_ = QVBoxLayout()
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(0)

        self.splitter = QSplitter()
        self.splitter.setHandleWidth(2)
        self.splitter.setOrientation(Qt.Orientation.Vertical)
        self.splitter.setContentsMargins(0, 0, 0, 0)
        self.splitter.addWidget(self.display)

        self._main_win.denoteSplitter('bookview', self.splitter)

        self.stats_dock = StatsDock(self)
        self.splitter.addWidget(self.stats_dock)
        self._main_win.maybeRestoreSplitterState('bookview')

        self.layout_.addWidget(self.toolbar)
        self.layout_.addWidget(self.splitter)
        self.layout_.addWidget(self.modeline)
        self.setLayout(self.layout_)

    def _initToolbar(self):
        # type: (BookView) -> None
        self.toolbar = QToolBar(self)
        self.toolbar.setIconSize(QSize(16, 16))

        self.actions = {
            'BookView.switchToShelves':
            {
                'name': 'Back to shelves',
                'func': lambda: self.switchToShelves(),
                'widget': self.toolbar,
            },
            'BookView.gotoCursorPosition':
            {
                'name': 'Cursor position',
                'func': lambda: self.gotoCursorPosition(),
                'func_ui': lambda: self.gotoCursorPositionAction(),
                'tooltip': 'Go to the cursor position. Hold Ctrl to move\
 cursor to your current position',
                'icon': 'cursor',
                'widget': self,
                'widget_ui': self.toolbar,
                'args_regex': '(m|move)',
                'args_func': lambda m: self.gotoCursorPosition(move=True),
            },
            'BookView.previousChapter':
            {
                'name': 'Previous chapter',
                'func': lambda: self.previousChapter(),
                'func_ui': lambda: self.previousChapterAction(),
                'tooltip': 'Go to the previous chapter. Hold Ctrl to move\
 cursor with you as well',
                'icon': 'arrow-left',
                'args_regex': '(m|move)',
                'args_func': lambda m: self.previousChapter(move_cursor=True),
                'widget': self,
                'widget_ui': self.toolbar,
            },
            'BookView.nextChapter':
            {
                'name': 'Next chapter',
                'func': lambda: self.nextChapter(),
                'func_ui': lambda: self.nextChapterAction(),
                'tooltip': 'Go to the next chapter. Hold Ctrl to move cursor\
 with you as well',
                'icon': 'arrow-right',
                'args_regex': '(m|move)',
                'args_func': lambda m: self.nextChapter(move_cursor=True),
                'widget': self,
                'widget_ui': self.toolbar,
            },
            'BookView.setChapter':
            {
                'func': lambda: self.setChapterAction(),
                'args_regex': r'(-?\d+|next|n|previous|prev|p)( (m|move))?',
                'args_func': lambda s: self.setChapterAction(*s.split()),
                'widget': self,
            },
            'BookView.skipLine':
            {
                'name': 'Skip line',
                'func': lambda: self.advanceLine(),
                'tooltip': 'Move cursor to next line',
                'icon': 'skip',
                'widget': self.toolbar,
            },
            'BookView.fillChars':
            {
                'func': lambda s: self.fillCharsAction(1),
                'args_regex': r'\d+',
                'args_func': lambda s: self.fillCharsAction(s),
                'widget': self,
            },
            'BookView.zoomIn':
            {
                'name': 'Increase font size',
                'func': lambda: self.display.zoomIn(),
                'icon': 't-up',
                'widget': self.toolbar,
            },
            'BookView.zoomOut':
            {
                'name': 'Decrease font size',
                'func': lambda: self.display.zoomOut(),
                'icon': 't-down',
                'widget': self.toolbar,
            }
        }  # type: ActionsInfo

        genActions(self.actions)

        self.pchap_action = self.actions[
            'BookView.previousChapter']['action_ui']
        self.nchap_action = self.actions[
            'BookView.nextChapter']['action_ui']
        self.skip_action = self.actions[
            'BookView.skipLine']['action']

        self.toolbar.insertSeparator(
            self.actions['BookView.gotoCursorPosition']['action'])

    def _initModeline(self):
        # type: (BookView) -> None
        self.modeline = Modeline(self)
        self.modeline.update_(title="No book loaded")

    def updateModeline(self):
        # type: (BookView) -> None
        if self.book is None:
            return
        self.modeline.update_(
            title=self.book.title,
            path=self.book.path,
            cursor_pos=self.cursor_pos,
            line_pos=self.line_pos,
            chap_pos=self.chapter_pos,
            viewed_chap_pos=self.viewed_chapter_pos,
            chap_total=len(self.book.chapters) - 1,
            progress=int(self.progress) if self.progress is not None else 0,
        )

    def _initChapter(self, reset=True):
        # type: (BookView, bool) -> None
        if not self.chapter_pos:
            self.chapter_pos = 0
            # This is the position of the chapter on actual display, which may
            #  not be the same as the chapter the cursor is on
            self.viewed_chapter_pos = 0

        # We split the text of the chapter to lines, and for each line the
        #  user types correctly, the `cursor_pos' (character position in
        #  chapter) is added to `persistent_pos' and the console is cleared.
        # We use the `line_pos' to set what line needs to be typed
        #  at the moment; this corresponds to the index of the line
        #  in `tobetyped_list'.
        if not self.cursor_pos or reset:
            self.cursor_pos = 0
            self.persistent_pos = 0

        if not self.progress:
            self.progress = 0

        self.setCursor()

        self.tobetyped = self.book.chapters[self.chapter_pos]['plain'] if\
            self.book and len(self.book.chapters) else ''

        self._prepTobetypedList()

        self.line_pos = self.calcLinePos(self.cursor_pos)

        self._setLine(self.line_pos)

    def _prepTobetypedList(self):
        # type: (BookView) -> None
        self.tobetyped_list = splittext(self.tobetyped, self.sdict,
                                        True, True, '\r')

    def setCursor(self):  # type: ignore[override]
        # type: (BookView) -> None
        self._cursor = QTextCursor(self.display.document())
        self.updateCursorPosition()
        self.display.setCursor(self._cursor)

        self.setMistakeCursor()

    def setMistakeCursor(self):
        # type: (BookView) -> None
        if self.cursor_pos is None:
            return
        self.mistake_cursor = QTextCursor(self.display.document())
        self.mistake_cursor.setPosition(self.cursor_pos)

    def updateCursorPosition(self, to_pos=None):
        # type: (BookView, int | None) -> None
        if self.cursor_pos is None:
            return
        pos = to_pos or self.cursor_pos
        self._cursor.setPosition(pos)
        self.highlight(full=False)

    def highlight(self, full=False):
        # type: (BookView, bool) -> None
        self.display.full_highlight = full
        self.display.update()

    def setSource(self, chapter):
        # type: (BookView, Chapter) -> None
        document = QTextDocument()
        document.setHtml(chapter['html'])

        for image in chapter['images']:
            pixmap = QPixmap()
            pixmap.loadFromData(image['raw'])
            document.addResource(QTextDocument.ImageResource,
                                 QUrl(image['link']), pixmap)

        self.display.setDocument(document)

    def anchorClicked(self, link):
        # type: (BookView, QUrl) -> None
        if self.book is None:
            return
        f = link.fileName()
        if link.scheme() in ["http", "https"]:
            self._controller.openUrl(link)
        elif f in self.book.chapter_lookup:
            pos = self.book.chapter_lookup[f]
            self.setChapter(pos)
        else:
            logger.error("{} not found".format(f))

    def setBook(self, book, save_data=None):
        # type: (BookView, Book, SaveData | None) -> None
        self.book = book
        if save_data:
            for p, v in save_data.items():
                self.__dict__[p] = v  # type: ignore[misc]
            self.cursor_pos = self.persistent_pos
            reset = False
        else:
            self.chapter_pos = 0
            reset = True

        self.chapter_lens = [chapter['len'] for chapter in self.book.chapters]
        self.total_len = sum(self.chapter_lens)

        if not self.stats_dock.connected:
            self.stats_dock.connectConsole(self._controller.console)

        if self.autosave is None:
            self.autosave = Autosave(self._console)
            self.autosave.save.connect(self.maybeSave)

        complete = book.progress == 100

        if self.chapter_pos is None:
            logger.error('setBook: self.chapter_pos is None')
        else:
            self.setChapter(self.chapter_pos, True, reset)

        if complete:
            self.markComplete()

    def setChapter(self, pos, move_cursor=False, reset=True):
        # type: (BookView, int, bool, bool) -> None
        if self.book is None or self.chapter_pos is None:
            logger.error(f'setChapter: Unexpected None. book: {self.book}, '
                         f'chapter_pos: {self.chapter_pos}')
            return

        # Normalise negative indices
        pos = pos if pos >= 0 else len(self.book.chapters) + pos

        # Check pos is in range
        if 0 <= pos < len(self.book.chapters):
            self.setSource(self.book.chapters[pos])
        else:
            logger.error(f'setChapter: pos {pos} is out of range '
                         f'(num chapters: {len(self.book.chapters)})')
            return

        self._controller.console.clear()

        self.viewed_chapter_pos = pos
        if move_cursor:
            self.chapter_pos = pos
            self._initChapter(reset)
            if isspaceorempty(self.tobetyped):
                logger.debug("Skipping empty chapter")
                self.setChapter(pos + 1, move_cursor)
            self.updateProgress()
        elif pos == self.chapter_pos:
            self.setCursor()
        elif pos < self.chapter_pos:
            self.highlight(full=True)
        self.updateModeline()
        self.display.updateFont()
        self.updateToolbarActions()

    def setChapterAction(self, pos=None, move=None):
        # type: (BookView, str | None | bool, str | None) -> None
        # If no argstr, Qt passes a boolean in the first argument
        if pos is None or type(pos) is bool:
            return
        m = True if move in ['move', 'm'] else False
        try:
            p = int(pos)
            self.setChapter(p, m)
        except (TypeError, ValueError):
            if pos in ['next', 'n']:
                self.nextChapter(m)
            elif pos in ['previous', 'prev', 'p']:
                self.previousChapter(m)

    def nextChapter(self, move_cursor=False):
        # type: (BookView, bool) -> None
        if self.book is None or self.chapter_pos is None:
            logger.error(f'nextChapter: Unexpected None. book: {self.book}, '
                         f'chapter_pos: {self.chapter_pos}')
            return
        pos = self.chapter_pos + 1 if move_cursor \
            else self.viewed_chapter_pos + 1
        if pos >= len(self.book.chapters):
            return
        self.setChapter(pos, move_cursor)

    def _keyboardModifiers(self):
        # type: (BookView) -> Qt.KeyboardModifiers | None
        modifiers = None
        instance = QApplication.instance()
        if isinstance(instance, QGuiApplication):
            modifiers = instance.keyboardModifiers()
        else:
            logger.error('gotoCursorPosition: QApplication.instance() is '
                         f'{type(instance)}, not QGuiApplication. This should '
                         'never happen.')
        return modifiers

    def previousChapter(self, move_cursor=False):
        # type: (BookView, bool) -> None
        if self.chapter_pos is None:
            logger.error('previousChapter: Unexpected None. chapter_pos: '
                         f'{self.chapter_pos}')
            return
        pos = self.chapter_pos - 1 if move_cursor \
            else self.viewed_chapter_pos - 1
        if pos < 0:
            return
        self.setChapter(pos, move_cursor)

    def nextChapterAction(self):
        # type: (BookView) -> None
        if self._keyboardModifiers() == Qt.KeyboardModifiers(
                Qt.KeyboardModifier.ControlModifier):
            self.nextChapter(True)
        else:
            self.nextChapter(False)

    def previousChapterAction(self):
        # type: (BookView) -> None
        if self._keyboardModifiers() == Qt.KeyboardModifiers(
                Qt.KeyboardModifier.ControlModifier):
            self.previousChapter(True)
        else:
            self.previousChapter(False)

    def fillCharsAction(self, n="1"):
        # type: (BookView, str) -> None
        h = self._console.highlighting_service
        if h:
            try:
                n = int(n)
            except ValueError:
                return
            h.fillChars(n)

    def recalcHighlighting(self):
        # type: (BookView) -> None
        h = self._console.highlighting_service
        if h:
            h._handleHighlighting(self._console.text())

    def calcLinePos(self, cursor_pos):
        # type: (BookView, int) -> int
        tally = line_pos = 0
        if (not self.tobetyped_list or
                not isinstance(self.tobetyped_list, list)):
            logger.error("Bad tobetyped_list; {}".format(self.tobetyped_list))
        for line in self.tobetyped_list:
            tally += len(line)
            if tally > cursor_pos:
                break
            line_pos += 1
            self.persistent_pos = tally
        return line_pos

    def _setLine(self, pos):
        # type: (BookView, int) -> None
        if self.tobetyped_list:
            if self.line_pos is not None and \
               self.line_pos > len(self.tobetyped_list):
                return logger.warning("line_pos out of range")
            if self.rdict:
                self.current_line = ManifoldStr(
                    self.tobetyped_list[pos],
                    self.rdict)  # type: str | ManifoldStr
            else:
                self.current_line = self.tobetyped_list[pos]

            # Trigger highlighting update in case line should be skipped (#89)
            # Has to be clear rather than direct recalc (#94)
            self._console.clear()
        else:
            logger.error("Bad tobetyped_list; {}".format(self.tobetyped_list))

    def advanceLine(self):
        # type: (BookView) -> None
        cs = self._controller.console.command_service
        if cs is not None:
            self._controller.console.clear()
            cs.advanceLine()

    def setSdict(self, sdict):
        # type: (BookView, SDict) -> None
        self.sdict = sdict
        if not self.book or self.cursor_pos is None:
            return
        self._prepTobetypedList()
        self.line_pos = self.calcLinePos(self.cursor_pos)
        self._setLine(self.line_pos)

    def setRdict(self, rdict):
        # type: (BookView, RDict) -> None
        self.rdict = rdict
        if not self.book or self.line_pos is None:
            return
        self._setLine(self.line_pos)

    def maybeSave(self):
        # type: (BookView) -> None
        if self.book and self.book.dirty:
            if self.persistent_pos is None or self.chapter_pos is None or \
               self.progress is None:
                logger.error('maybeSave: Unexpected None in positioning '
                             f'variables. persistent_pos: '
                             '{self.persistent_pos}, '
                             f'chapter_pos: {self.chapter_pos}, progress: '
                             f'{self.progress}')
                return
            logger.debug(f"Saving progress in '{self.book.title}'")
            data = {'persistent_pos': self.persistent_pos,
                    'chapter_pos': self.chapter_pos,
                    'progress': self.progress}  # type: SaveData
            if self._library.save(self.book, data):  # type: ignore[arg-type]
                self.book.dirty = False
            else:               # Saving failed
                logger.info("Can't save. Deactivating autosave.")
                self.autosave.on = False

    def switchToShelves(self):
        # type: (BookView) -> None
        cs = self._controller.console.command_service
        if cs is not None:
            cs.switch('shelves')

    def gotoCursorPosition(self, move=False):
        # type: (BookView, bool) -> None
        if self.chapter_pos is None:
            return
        self._controller.console.clear()
        if move:
            self.setChapter(self.viewed_chapter_pos, True)
            self.updateProgress()
        else:
            if self.viewed_chapter_pos != self.chapter_pos:
                self.setChapter(self.chapter_pos)
            self.display.centreAroundCursor()

    def gotoCursorPositionAction(self):
        # type: (BookView) -> None
        if self._keyboardModifiers() == Qt.KeyboardModifiers(
                Qt.KeyboardModifier.ControlModifier):
            self.gotoCursorPosition(True)
        else:
            self.gotoCursorPosition(False)

    def updateToolbarActions(self):
        # type: (BookView) -> None
        self.nchap_action.setDisabled(False)
        self.pchap_action.setDisabled(False)
        if not self.book:
            return
        if self.viewed_chapter_pos == len(self.book.chapters) - 1:
            self.nchap_action.setDisabled(True)
        if self.viewed_chapter_pos == 0:
            self.pchap_action.setDisabled(True)

    def updateProgress(self):
        # type: (BookView) -> None
        if not self.chapter_lens or not self.total_len or \
           self.persistent_pos is None or self.book is None:
            return

        typed = self.persistent_pos
        for chapter_len in self.chapter_lens[0:self.chapter_pos]:
            typed += chapter_len

        self.progress = (typed / self.total_len) * 100
        self.book.updateProgress(self.progress)
        self.book.dirty = True

    @property
    def font_size(self):
        # type: (BookView) -> int
        return self.display.font_size

    @font_size.setter
    def font_size(self, val):
        # type: (BookView, int) -> None
        self.display.font_size = val

    @property
    def font_family(self):
        # type: (BookView) -> str
        return self.display.font_family

    @font_family.setter
    def font_family(self, val):
        # type: (BookView, str) -> None
        self.display.font_family = val

    def onLastChapter(self):
        # type: (BookView) -> bool
        if self.book is None or not len(self.book.chapters):
            return True
        return self.chapter_pos == len(self.book.chapters)-1

    def markComplete(self):
        # type: (BookView) -> None
        self.cursor_pos = self.persistent_pos = len(self.tobetyped)
        self.setCursor()
        self.progress = 100
        if self.book is not None:
            self.book.updateProgress(self.progress)
        else:
            logger.error('markComplete: self.book is None')
        self.updateModeline()


if TYPE_CHECKING:
    from qt import (  # noqa: F401
        QPaintEvent, QKeyEvent, QWheelEvent, QShowEvent, QIcon, QAction)
    from retype.ui import MainWin  # noqa: F401
    from retype.controllers import MainController  # noqa: F401
    from typing import Union, Callable, Dict, TypedDict, Never  # noqa: F401
    from retype.extras.metatypes import (  # noqa: F401
        SaveData, BookViewSettings, Chapter, SDict, RDict, Book, ActionsInfo)
    Shortcut = Union[QKeySequence, QKeySequence.StandardKey, str, int]
