rule fit:
    input:
        "out/selected_{year}.root"
    output:
        "out/fit_{year}.root"
    log:
        "logs/fit_{year}.log"
    shell:
        "root -l -b -q '../macros/fit.C' > {log}"
