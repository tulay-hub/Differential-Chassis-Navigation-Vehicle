#include "h7_scan_filter_cpp/scan_filter.hpp"

#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>
#include <sensor_msgs/msg/laser_scan.hpp>
#include <diagnostic_msgs/msg/diagnostic_array.hpp>
#include <algorithm>
#include <array>
#include <chrono>
#include <cstring>
#include <deque>
#include <memory>
#include <sstream>
#include <string>

using Cloud = sensor_msgs::msg::PointCloud2;
using Scan = sensor_msgs::msg::LaserScan;
using Steady = std::chrono::steady_clock;
static double monotonic() { return std::chrono::duration<double>(Steady::now().time_since_epoch()).count(); }
static int64_t stamp_ns(const builtin_interfaces::msg::Time &t) { return int64_t(t.sec)*1000000000LL+t.nanosec; }
static float read_float(const uint8_t *data, bool big) {
  const uint16_t one=1;
  const bool host_big=(*reinterpret_cast<const uint8_t*>(&one)==0);
  uint8_t bytes[4];
  if (big!=host_big) std::reverse_copy(data, data+4, bytes); else std::memcpy(bytes, data, 4);
  float result; std::memcpy(&result, bytes, 4); return result;
}

class ScanFilter : public rclcpp::Node {
 public:
  ScanFilter() : Node("h7_scan_filter") {
    h7_scan::Config c;
    auto number=[this](const char *key, double value) { return declare_parameter<double>(key, value); };
    base_=declare_parameter<std::string>("target_frame", "base_footprint");
    c.min_height=number("min_height", .28); c.max_height=number("max_height", .33);
    c.range_min=number("range_min", .5); c.range_max=number("range_max", 20.);
    c.angle_min=number("angle_min", c.angle_min); c.angle_max=number("angle_max", c.angle_max);
    c.angle_increment=number("angle_increment", c.angle_increment);
    c.support_radius=number("support_radius_m", c.support_radius);
    c.support_radius_scale=number("support_radius_scale", c.support_radius_scale);
    c.support_radius_max=number("support_radius_max_m", c.support_radius_max);
    c.min_neighbors=declare_parameter<int>("min_spatial_neighbors", c.min_neighbors);
    c.cluster_gap=number("depth_cluster_gap_m", c.cluster_gap);
    c.cluster_width=number("depth_cluster_width_m", c.cluster_width);
    c.representative_quantile=number("representative_quantile", c.representative_quantile);
    c.center_bins=declare_parameter<bool>("center_angle_bins", true);
    c.enabled=declare_parameter<bool>("filter_enabled", true);
    config_=c; filter_=std::make_unique<h7_scan::Filter>(c);
    scan_time_=number("scan_time", .05); max_age_=number("max_input_age_s", .7);
    compatibility_=declare_parameter<bool>("publish_compatibility_scan", true);
    input_=declare_parameter<std::string>("input_topic", "/points_merged");
    const auto raw=declare_parameter<std::string>("raw_topic", "/scan_unfiltered");
    const auto filtered=declare_parameter<std::string>("filtered_topic", "/scan_filtered");
    const auto legacy=declare_parameter<std::string>("compatibility_topic", "/scan_merged");
    if (base_.empty() || !std::isfinite(scan_time_) || scan_time_<=0 ||
        !std::isfinite(max_age_) || max_age_<=0 || raw==filtered ||
        (compatibility_ && (legacy==raw || legacy==filtered)))
      throw std::invalid_argument("Invalid output topics, frame or timing parameters");
    auto qos=rclcpp::SensorDataQoS().keep_last(4);
    raw_=create_publisher<Scan>(raw, qos); filtered_=create_publisher<Scan>(filtered, qos);
    if (compatibility_) compatibility_pub_=create_publisher<Scan>(legacy, qos);
    diag_=create_publisher<diagnostic_msgs::msg::DiagnosticArray>("/h7_mapping/scan_diagnostics", 10);
    sub_=create_subscription<Cloud>(input_, qos, [this](Cloud::ConstSharedPtr m) { receive(*m); });
    timer_=create_wall_timer(std::chrono::seconds(1), [this] { diagnostics(); });
    RCLCPP_INFO(get_logger(), "C++ scan filter: z=[%.3f, %.3f] m, %zu bins, compatibility=%s",
                c.min_height, c.max_height, filter_->bins(), compatibility_ ? "true" : "false");
  }
 private:
  void receive(const Cloud &m) {
    ++received_;
    try {
      const double begin=monotonic(); const int64_t stamp=stamp_ns(m.header.stamp);
      const double age=(get_clock()->now().nanoseconds()-stamp)/1e9;
      if (m.header.frame_id!=base_) throw std::runtime_error("Expected an already deskewed cloud in "+base_);
      if (stamp<=last_stamp_) throw std::runtime_error("Non-increasing cloud timestamp");
      if (age<-.1 || age>max_age_) throw std::runtime_error("Cloud is stale or in the future");
      if (uint64_t(m.width)*m.point_step>m.row_step || uint64_t(m.row_step)*m.height>m.data.size())
        throw std::runtime_error("Truncated PointCloud2 layout");
      std::array<uint32_t,3> offsets{};
      for (size_t i=0; i<3; ++i) {
        const std::string name=i==0?"x":(i==1?"y":"z");
        auto field=std::find_if(m.fields.begin(), m.fields.end(), [&name](const auto &f) { return f.name==name; });
        if (field==m.fields.end() || field->datatype!=7 || field->count!=1 ||
            uint64_t(field->offset)+4>m.point_step) throw std::runtime_error("Expected scalar FLOAT32 XYZ");
        offsets[i]=field->offset;
      }
      std::vector<h7_scan::Point> points; points.reserve(size_t(m.width)*m.height);
      for (uint32_t row=0; row<m.height; ++row) for (uint32_t col=0; col<m.width; ++col) {
        const auto data=m.data.data()+size_t(row)*m.row_step+size_t(col)*m.point_step;
        points.push_back({read_float(data+offsets[0],m.is_bigendian),
                          read_float(data+offsets[1],m.is_bigendian),
                          read_float(data+offsets[2],m.is_bigendian)});
      }
      latest_=filter_->process(points);
      Scan raw; raw.header=m.header; raw.angle_min=filter_->raw_angle_min();
      raw.angle_max=filter_->raw_angle_max(); raw.angle_increment=filter_->increment();
      raw.time_increment=0; raw.scan_time=float(scan_time_);
      raw.range_min=float(config_.range_min); raw.range_max=float(config_.range_max); raw.ranges=latest_.raw;
      Scan filtered=raw; filtered.ranges=latest_.filtered;
      filtered.angle_min=filter_->filtered_angle_min(); filtered.angle_max=filter_->filtered_angle_max();
      raw_->publish(raw); filtered_->publish(filtered);
      if (compatibility_) {
        // Do not compete with an old converter or a second filter instance.
        if (get_publishers_info_by_topic(compatibility_pub_->get_topic_name()).size()>1)
          throw std::runtime_error("Another /scan_merged publisher exists; compatibility output blocked");
        compatibility_pub_->publish(filtered);
      }
      last_stamp_=stamp; last_receipt_=begin; ++published_; last_error_.clear();
      if (latest_.filtered_bins==0) ++empty_;
      costs_.push_back((monotonic()-begin)*1000.); if (costs_.size()>400) costs_.pop_front();
      times_.push_back(begin); if (times_.size()>400) times_.pop_front();
    } catch (const std::exception &e) {
      ++rejected_; last_error_=e.what();
      RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 3000, "%s", last_error_.c_str());
    }
  }
  void diagnostics() {
    const bool healthy=last_receipt_>0 && monotonic()-last_receipt_<max_age_ && last_error_.empty();
    auto costs=std::vector<double>(costs_.begin(),costs_.end()); std::sort(costs.begin(),costs.end());
    const double p95=costs.empty()?0:costs[size_t(.95*double(costs.size()-1))];
    const double hz=times_.size()<2?0:double(times_.size()-1)/(times_.back()-times_.front());
    std::ostringstream summary;
    summary<<"{\"received\":"<<received_<<",\"published\":"<<published_<<",\"rejected\":"<<rejected_
           <<",\"empty_scans\":"<<empty_<<",\"height_points\":"<<latest_.height_points
           <<",\"unsupported_points\":"<<latest_.unsupported_points<<",\"raw_bins\":"<<latest_.raw_bins
           <<",\"filtered_bins\":"<<latest_.filtered_bins<<",\"multiple_depth_bins\":"<<latest_.multiple_depth_bins
           <<",\"output_hz\":"<<hz<<",\"processing_p95_ms\":"<<p95
           <<",\"healthy\":"<<(healthy?"true":"false")<<"}";
    diagnostic_msgs::msg::DiagnosticArray array; array.header.stamp=now();
    diagnostic_msgs::msg::DiagnosticStatus status;
    status.name="H7 C++ scan filtering"; status.hardware_id="dual_mid360s";
    status.level=healthy?0:2; status.message=healthy?"Filtering deskewed pointcloud":(last_error_.empty()?"Missing input":last_error_);
    diagnostic_msgs::msg::KeyValue item; item.key="summary"; item.value=summary.str(); status.values.push_back(item);
    array.status.push_back(status); diag_->publish(array);
  }
  std::string base_,input_,last_error_;
  h7_scan::Config config_; std::unique_ptr<h7_scan::Filter> filter_;
  h7_scan::Result latest_; bool compatibility_; double scan_time_,max_age_,last_receipt_=-1;
  int64_t last_stamp_=-1;
  uint64_t received_=0,published_=0,rejected_=0,empty_=0;
  std::deque<double> costs_,times_;
  rclcpp::Publisher<Scan>::SharedPtr raw_,filtered_,compatibility_pub_;
  rclcpp::Publisher<diagnostic_msgs::msg::DiagnosticArray>::SharedPtr diag_;
  rclcpp::Subscription<Cloud>::SharedPtr sub_; rclcpp::TimerBase::SharedPtr timer_;
};
int main(int argc, char **argv) {
  rclcpp::init(argc,argv);
  try { rclcpp::spin(std::make_shared<ScanFilter>()); }
  catch (const std::exception &e) { RCLCPP_FATAL(rclcpp::get_logger("h7_scan_filter"), "%s",e.what()); rclcpp::shutdown(); return 1; }
  rclcpp::shutdown(); return 0;
}
