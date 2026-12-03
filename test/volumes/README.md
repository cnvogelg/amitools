# Volumes Directory

This directory can hold a number of sub-directories used for extra testing.
The files expected there are copyrighted and thus are not checked in.
If you want to run the extra test place the following directories there:

  - *sc* Installation Directory of SAS/C 6.58 for Amiga. This is optional:
    the `apps/sas_c/sc` fixture is the default SAS/C source (see
    `apps/sas_c/README.md`). Set `SASC_INSTALL_DIR=volumes/sc` to use this one.
  - *wb* Workbench 3.1.4 and Module 3.1.4 disk contents. Use `build_wb.sh`
    script to fill directory from original ADF disk images.
