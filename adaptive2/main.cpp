#include "third_party/csv-parser/csv.hpp"

#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace {

std::string_view trim(std::string_view value) {
    constexpr std::string_view whitespace = " \t\r\n";
    const auto first = value.find_first_not_of(whitespace);
    if (first == std::string_view::npos) {
        return {};
    }
    return value.substr(first, value.find_last_not_of(whitespace) - first + 1);
}

template<class PathChar>
int clean_file(const PathChar* input_name, const PathChar* output_name, bool drop_incomplete, bool verbose) {
    try {
        const std::filesystem::path input_path(input_name);
        const std::filesystem::path output_path(output_name);
        if (std::filesystem::exists(output_path) && std::filesystem::equivalent(input_path, output_path)) {
            throw std::runtime_error("Input and output must be different files");
        }

        csv::CSVFormat format;
        format.delimiter(',').header_row(0).variable_columns(csv::VariableColumnPolicy::KEEP);
#ifdef _WIN32
        // The reader's filename overload uses a narrow path. A stream accepts native wide paths.
        std::ifstream input(input_path, std::ios::binary);
        if (!input) {
            throw std::runtime_error("Could not open the input CSV");
        }
        csv::CSVReader reader(input, format);
#else
        csv::CSVReader reader(input_path.native(), format);
#endif
        const auto& headers = reader.get_col_names();
        if (headers.empty()) {
            throw std::runtime_error("Input CSV has no header");
        }

        std::ofstream output(output_path, std::ios::binary);
        if (!output) {
            throw std::runtime_error("Could not open the output CSV");
        }

        auto writer = csv::make_csv_writer(output);
        writer.set_auto_flush(false);
        std::vector<std::string_view> fields;
        fields.reserve(headers.size());
        for (const auto& header : headers) {
            fields.push_back(trim(header));
        }
        writer << fields;

        std::size_t written = 0;
        std::size_t skipped = 0;
        for (const auto& row : reader) {
            if (row.size() > headers.size()) {
                throw std::runtime_error("Too many fields in CSV record " + std::to_string(written + skipped + 2));
            }

            fields.clear();
            for (std::size_t i = 0; i < row.size(); ++i) {
                fields.push_back(trim(row[i].get_sv()));
            }
            fields.resize(headers.size());

            const auto missing = std::count_if(fields.begin(), fields.end(), [](std::string_view field) {
                return field.empty();
            });
            if (static_cast<std::size_t>(missing) == fields.size() || (drop_incomplete && missing > 0)) {
                ++skipped;
                continue;
            }
            writer << fields;
            ++written;
        }

        writer.flush();
        output.close();
        if (!output) {
            throw std::runtime_error("Could not finish writing the output CSV");
        }
        if (verbose) {
            std::cerr << "Wrote " << written << " data rows and skipped " << skipped << ".\n";
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "clean_csv: " << error.what() << '\n';
        return 1;
    }
}

} // namespace

#ifdef CLEAN_CSV_SHARED
#ifdef _WIN32
#define CLEAN_CSV_EXPORT __declspec(dllexport)
#else
#define CLEAN_CSV_EXPORT __attribute__((visibility("default")))
#endif

extern "C" CLEAN_CSV_EXPORT int clean_csv_file(
    const std::filesystem::path::value_type* input,
    const std::filesystem::path::value_type* output,
    int drop_incomplete
) {
    return clean_file(input, output, drop_incomplete != 0, false);
}
#else
int main(int argc, char* argv[]) {
    const bool drop_incomplete = argc == 4 && std::string_view(argv[3]) == "--drop-incomplete";
    if (argc != 3 && !drop_incomplete) {
        std::cerr << "Usage: clean_csv INPUT.csv OUTPUT.csv [--drop-incomplete]\n";
        return 2;
    }
    return clean_file(argv[1], argv[2], drop_incomplete, true);
}
#endif
