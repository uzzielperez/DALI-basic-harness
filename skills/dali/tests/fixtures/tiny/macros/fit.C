#include "sel.h"
#include <TFile.h>
void fit() {
  TFile *in = TFile::Open("out/selected.root");
  TFile out("out/fit_2024.root", "RECREATE");
  std::ofstream log("out/fit.log");
}
