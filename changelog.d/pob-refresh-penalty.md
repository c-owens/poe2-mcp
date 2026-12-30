--- Infrastructure ---
* Add `--penalty` to `scripts/pob_refresh.py`: PoB guesses the elemental resistance penalty and resets it on every import, so pass the real one when resistances do not match the game; the penalty in use is now always printed
