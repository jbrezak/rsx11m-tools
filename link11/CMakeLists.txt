cmake_minimum_required(VERSION 3.5)

project(dumpobj LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 11)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

file(GLOB dumpobj_SRC
     "dumpobj/dumpobj.cpp"
)

add_executable(dumpobj ${dumpobj_SRC})

project(link11 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 11)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

execute_process(COMMAND git rev-list HEAD --count
                OUTPUT_VARIABLE GIT_REV
                ERROR_QUIET
                OUTPUT_STRIP_TRAILING_WHITESPACE
                WORKING_DIRECTORY ${CMAKE_SOURCE_DIR}
)

execute_process(COMMAND git log --pretty=format:%h -n 1
                OUTPUT_VARIABLE GIT_COMMIT
                ERROR_QUIET
                OUTPUT_STRIP_TRAILING_WHITESPACE
                WORKING_DIRECTORY ${CMAKE_SOURCE_DIR}
)
# a source archive has no git history: LINK11_REV and LINK11_COMMIT (environment) name the revision, so that a build from an archive, in a container
# or from a clone shows the same version in its maps (make-world.sh passes them)
if(DEFINED ENV{LINK11_REV} AND NOT "$ENV{LINK11_REV}" STREQUAL "")
    set(GIT_REV "$ENV{LINK11_REV}")
endif()
if(DEFINED ENV{LINK11_COMMIT} AND NOT "$ENV{LINK11_COMMIT}" STREQUAL "")
    set(GIT_COMMIT "$ENV{LINK11_COMMIT}")
endif()

set(VERSION "#define APP_REVISION_STRING \"${GIT_COMMIT}\"\n"
            "#define APP_VERSION ${GIT_REV}\n"
            "#define APP_VERSION_STRING \"V0.${GIT_REV}\"\n"
)


# generate version.h
include_directories(${CMAKE_BINARY_DIR})
file(WRITE ${CMAKE_BINARY_DIR}/version.h ${VERSION})

file(GLOB link11_SRC
     "src/main.cpp"
     "src/olb.cpp"
     "src/objformat.cpp"
     "src/passstate.cpp"
     "src/pass1.cpp"
     "src/pass15.cpp"
     "src/olbsearch.cpp"
     "src/stbimport.cpp"
     "src/passmap.cpp"
     "src/alloc.cpp"
     "src/rld.cpp"
     "src/pass2.cpp"
     "src/pass2done.cpp"
     "src/tables.cpp"
     "src/tkbmap.cpp"
     "src/tsk.cpp"
     "src/stb.cpp"
     "src/filespec.cpp"
     "src/tkbcmd.cpp"
     "src/util.cpp"
     "src/tkberror.cpp"
     "src/odl.cpp"
    "src/ovl.cpp"
    "src/ovltab.cpp"
     "src/main.h"
)

add_executable(link11 ${link11_SRC} ${CMAKE_BINARY_DIR}/version.h)

# Legacy regression helper tools (see README, "Testing Strategy")
add_executable(testrunner testrunner/testrunner.cpp testrunner/testlist.cpp)
add_executable(testanalyzer testanalyzer/testanalyzer.cpp)

# GTest unit tests, run with ctest. Disable with -DPCLINK11_TESTS=OFF
option(PCLINK11_TESTS "Build GTest unit tests" ON)
if(PCLINK11_TESTS)
    enable_testing()
    add_subdirectory(unittests)

    # RSX-11M fixture checks (python tools): manifest hashes, and macro11 objects vs the native TKB map
    find_package(Python3 COMPONENTS Interpreter)
    if(Python3_FOUND)
        # The system's own files the checks read (libraries, symbol tables) are not in git; a check that needs them is
        # skipped (status 77) when they are not there.
        set(NEEDS_PY ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/needs_fixtures.py)
        set(NEEDS_FX ${NEEDS_PY} --require ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/testmd5/testmd5.tsk --)
        set(NEEDS ${NEEDS_PY} --require ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/testmd5/testmd5.tsk --)
        foreach(fx testmd5 dnsupd)
            set(fxdir ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/${fx})
            add_test(NAME fixture_${fx}_manifest
                     COMMAND ${NEEDS} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_fixture_manifest.py ${fxdir})
            add_test(NAME fixture_${fx}_psects
                     COMMAND ${NEEDS_FX} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/compare_psects.py ${fxdir}/${fx}.map ${fxdir})
        endforeach()
        # link the testmd5 objects with link11 and compare with the native TKB task image
        add_test(NAME fixture_testmd5_image
                 COMMAND ${NEEDS_FX} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_image.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/testmd5)
        # link dnsupd as an ID task and compare the I and D images with the native task
        add_test(NAME fixture_dnsupd_image
                 COMMAND ${NEEDS} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_image.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/dnsupd)
        # RSXTERM: library APRs, supervisor and autoload vectors of nested overlay segments, ODL order, against the native task
        add_test(NAME fixture_rsxterm_image
                 COMMAND ${NEEDS} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_image.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/rsxterm)
        # SMBACP: an ID ACP with a deep overlay tree and two supervisor libraries (RESSUP), against a fresh native TKB task
        add_test(NAME fixture_smbacp_image
                 COMMAND ${NEEDS} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_image.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/smbacp)
        # SMSRES: a /MU ID task (the SMBD daemon image) with the SMS* overlay tree, against a fresh native TKB task
        add_test(NAME fixture_smsres_image
                 COMMAND ${NEEDS} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_image.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/smsres)
        # PTYCOM: a common at a fixed base without a header: the label ($APRMP) and the symbol file as native
        add_test(NAME fixture_ptycom_image
                 COMMAND ${NEEDS} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_image.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/ptycom)
        # a symbol file (.STB) as a source of symbol definitions, selective (--ss) and whole
        add_test(NAME stb_symbols
                 COMMAND ${NEEDS_PY} --require ${CMAKE_SOURCE_DIR}/unittests/data/rndrv.stb -- ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_stb.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/unittests/data/rndrv.stb)
        # RESSUP: the vectors to a supervisor-mode library, its request entry in the label
        add_test(NAME suplib_vectors
                 COMMAND ${NEEDS_PY} --require ${CMAKE_SOURCE_DIR}/unittests/data/crpsmb.tsk -- ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_suplib.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/unittests/data/crpsmb.tsk ${CMAKE_SOURCE_DIR}/unittests/data/crpsmb.stb)
        # a TKB command file (--tkb) for a device driver: no header, partition base, STACK=0, the symbol file
        add_test(NAME fixture_tkb_driver
                 COMMAND ${NEEDS} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_tkb_command.py $<TARGET_FILE:link11>)
        # the third output of a TKB command file names the symbol file
        add_test(NAME fixture_tkb_stb_name
                 COMMAND ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_tkb_stb_name.py $<TARGET_FILE:link11>)
        # LINK11_LOWER_NAMES: lower-case task, map and symbol file names (the build tree)
        add_test(NAME fixture_tkb_lower_names
                 COMMAND ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_lower_names.py $<TARGET_FILE:link11>)
        # TKB diagnostics raised while reading the objects (E17, E18)
        add_test(NAME fixture_tkb_errors
                 COMMAND ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_errors.py $<TARGET_FILE:link11>)
        # the /CR global cross reference appended to the map
        add_test(NAME fixture_cross_reference
                 COMMAND ${NEEDS_FX} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_cref.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/testmd5)
        # the header words UIC=, ODTV= and TSKV= set
        add_test(NAME fixture_header_options
                 COMMAND ${NEEDS_FX} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_header_options.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/testmd5)
        # the label words the /PR, PRI and EXTTSK options set
        add_test(NAME fixture_label_options
                 COMMAND ${NEEDS_FX} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_label_options.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/testmd5)
        # link dnsupd against the native SYSLIB/IPLIB/BQTLIB and compare the modules pulled with the native map
        add_test(NAME fixture_dnsupd_libraries
                 COMMAND ${NEEDS} ${Python3_EXECUTABLE} -I ${CMAKE_SOURCE_DIR}/tools/check_olb_link.py $<TARGET_FILE:link11>
                         ${CMAKE_SOURCE_DIR}/fixtures/rsx11m/dnsupd)
        set_tests_properties(fixture_testmd5_psects fixture_dnsupd_psects fixture_testmd5_image fixture_cross_reference fixture_header_options
                             fixture_label_options stb_symbols suplib_vectors fixture_testmd5_manifest fixture_dnsupd_manifest fixture_dnsupd_image fixture_rsxterm_image
                             fixture_smbacp_image fixture_smsres_image fixture_ptycom_image fixture_tkb_driver
                             fixture_dnsupd_libraries PROPERTIES SKIP_RETURN_CODE 77)
    endif()
endif()
