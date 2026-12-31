# Unit tests for pclink11 (GoogleTest). Enabled with -DPCLINK11_TESTS=ON.
#
#   test_options - in-process tests of command line parsing (main.cpp compiled
#                  with main renamed, so the parser functions can be called)
#   test_lda     - end-to-end tests: run the link11 executable on the .obj
#                  fixtures in data/ and check the produced .LDA files

find_package(GTest REQUIRED)
include(GoogleTest)

# The linker sources, built as a library with main() renamed out of the way
add_library(pclink11_core STATIC
    ../src/main.cpp ../src/olb.cpp ../src/objformat.cpp ../src/passstate.cpp ../src/pass1.cpp ../src/pass15.cpp ../src/olbsearch.cpp ../src/stbimport.cpp ../src/passmap.cpp ../src/alloc.cpp ../src/rld.cpp ../src/pass2.cpp ../src/pass2done.cpp ../src/tables.cpp ../src/tkbmap.cpp ../src/tsk.cpp ../src/stb.cpp ../src/filespec.cpp ../src/tkbcmd.cpp ../src/util.cpp ../src/tkberror.cpp ../src/odl.cpp
    ../src/ovl.cpp
    ../src/ovltab.cpp)
target_compile_definitions(pclink11_core PRIVATE main=pclink11_main)
target_include_directories(pclink11_core PUBLIC ../src ${CMAKE_BINARY_DIR})

add_executable(test_options test_options.cpp)
target_link_libraries(test_options pclink11_core GTest::gtest_main)

add_executable(test_lda test_lda.cpp)
target_link_libraries(test_lda GTest::gtest_main)
target_include_directories(test_lda PRIVATE ..)
target_compile_definitions(test_lda PRIVATE
    PCLINK11_EXE="$<TARGET_FILE:link11>"
    TEST_DATA_DIR="${CMAKE_CURRENT_SOURCE_DIR}/data")
add_dependencies(test_lda link11)

add_executable(test_olb test_olb.cpp)
target_link_libraries(test_olb pclink11_core GTest::gtest_main)
target_compile_definitions(test_olb PRIVATE FIXTURE_DIR="${CMAKE_SOURCE_DIR}/fixtures/rsx11m")

add_executable(test_odl test_odl.cpp)
target_link_libraries(test_odl pclink11_core GTest::gtest_main)
add_executable(test_ovl test_ovl.cpp)
target_link_libraries(test_ovl pclink11_core GTest::gtest_main)
add_executable(test_tkberror test_tkberror.cpp)
target_link_libraries(test_tkberror pclink11_core GTest::gtest_main)
add_executable(test_stb test_stb.cpp)
target_link_libraries(test_stb pclink11_core GTest::gtest_main)

# GoogleTest 1.17 needs C++17; the linker itself stays C++11
set_target_properties(test_options test_lda test_olb test_stb test_tkberror test_odl test_ovl PROPERTIES CXX_STANDARD 17 CXX_STANDARD_REQUIRED ON)

gtest_discover_tests(test_options)
gtest_discover_tests(test_lda)
gtest_discover_tests(test_olb)
gtest_discover_tests(test_stb)
gtest_discover_tests(test_tkberror)
gtest_discover_tests(test_odl)
gtest_discover_tests(test_ovl)
