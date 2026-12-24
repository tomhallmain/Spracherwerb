"""The startup code loads. Nothing is started: a main window begins an activity,
which asks the LLM."""


def test_the_start_module_and_main_window_can_be_imported(qapp):
    from Spracherwerb.app import main
    from Spracherwerb.ui.main_window import MainWindow

    assert callable(main)
    assert callable(MainWindow)
